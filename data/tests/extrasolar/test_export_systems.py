"""The star systems in the extrasolar export: the System tiles, their checks,
the tier, the render tree and the planet files of systems."""

import math
from dataclasses import replace

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.stars.families import COMPACT_ROOT
from space_map_data.download.providers.stars import el_badry, msc, wds
from space_map_data.export.extrasolar import (
    build,
    citations,
    disks,
    render,
    system_index,
    tiles,
)
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.extrasolar.reader import ExportReader, NodeInfo
from space_map_data.export.extrasolar.systems import (
    Refs,
    check_metadata,
    refs_by_unit,
    unit_positions,
)
from space_map_data.export.swap import ExportRefused
from space_map_data.extrasolar import families
from space_map_data.extrasolar.ids import cell_of, encode, table_of
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sky import region_cells, region_of
from space_map_data.extrasolar.systems import drawn
from space_map_data.extrasolar.tables import METADATA, SYSTEM, SYSTEM_TABLE, TABLES
from space_map_data.skycultures.licences import combined
from tests.extrasolar.export_registry import (
    Basis,
    Held,
    Node,
    planet,
    pulsar,
    random_stars,
    star,
    write_registry,
)
from tests.extrasolar.test_export import _files


@pytest.fixture(autouse=True)
def _small(monkeypatch):
    monkeypatch.setitem(tiles.MAX_ROWS, "metadata", 12)
    monkeypatch.setitem(tiles.MAX_ROWS, "point-source", 4)
    monkeypatch.setitem(tiles.MAX_ROWS, "binary-orbit", 2)
    monkeypatch.setitem(tiles.MAX_ROWS, "system", 2)
    monkeypatch.setattr(render, "NODE_ROWS", 6)
    monkeypatch.setattr(render, "BATCH_ROWS", 40)


@pytest.fixture
def out(tmp_path):
    return tmp_path / "space-map-extrasolar"


# Node indexes of SYSTEMS, then of Kepler-16.
AB, ALPHA_CEN, POINT, PAIR, KEPLER = range(5)
# The star index of Kepler-16, after the stars in no system.
KEPLER_STAR = 36


def _stars() -> list[dict]:
    """α Cen A, B and C (C has no 5σ parallax and its system's distance), a
    point that holds two stars, a resolved pair, stars in no system, and
    Kepler-16, a point that holds its pair."""
    proxima = star(217.43, -62.68, 768.0, 11.1, snr=3, distance=1.3)
    proxima |= {"distance_method": "system-parallax", "distance_source": "star-systems"}
    return [
        star(219.902, -60.834, 750.0, 0.5),
        star(219.896, -60.8375, 750.0, 1.4),
        proxima,
        star(80.0, 46.0, 76.0, 0.1, name="Capella"),
        star(120.0, -30.0, 5.0, 9.0),
        star(120.001, -30.0, 5.0, 9.5),
        *random_stars(30, seed=31),
        star(289.0757, 51.7575, 13.3, 11.7, name="Kepler-16"),
    ]


SYSTEMS = [
    Node((("star", 0, "A"), ("star", 1, "B"))),
    Node(
        (("system", AB, "AB"), ("star", 2, "C")),
        label="AB-C",
        name="Alpha Centauri",
        qid="Q1",
        basis=Basis("system-parallax", ("gaia-dr4",)),
    ),
    Node((("entry", None, "Aa"), ("entry", None, "Ab")), point=3),
    Node(
        (("star", 4, "A"), ("star", 5, "B")),
        basis=Basis("system-paper", ("literature",), paper=4),
    ),
]


# Doyle et al. 2011, with the node of the Gaia DR3 orbit, as `drawn` gives it.
KEPLER_PAIR = {
    "first": 0,
    "second": 1,
    "ra": 289.0757,
    "dec": 51.7575,
    "period": 41.07922,
    "semi_major_axis": 0.22431,
    "semi_major_axis_arcsec": None,
    "eccentricity": 0.15944,
    "inclination": 90.3401,
    "node_ascending": True,
    "arg_periastron": 263.464,
    "epoch": 2455212.12316,
    "mean_anomaly": 188.888,
    "phase": "osculating",
    "barycentre": 0.227,
    "mass_ratio_source": "literature",
    "period_source": "literature",
    "semi_major_axis_source": "literature",
    "eccentricity_source": "literature",
    "inclination_source": "literature",
    "node_source": "gaia-dr4-orbits",
    "arg_periastron_source": "literature",
    "epoch_source": "literature",
    "assumed": [],
    "computed": [],
    "references": [
        {"source": "literature", "reference": "doyle_2011"},
        {"source": "gaia-dr4-orbits", "reference": "4338096422163308546"},
    ],
}
DOYLE = [{"source": "literature", "reference": "doyle_2011"}]
KEPLER_16 = Node(
    (("held", None, "A"), ("held", None, "B")),
    point=KEPLER_STAR,
    orbit=drawn.scene(KEPLER_PAIR, 8.199),
    held={
        "A": Held(
            "Kepler-16 A",
            {
                "mass": 0.6897,
                "mass_source": "literature",
                "radius": 0.6489,
                "radius_source": "literature",
                "teff": 4450.0,
                "teff_source": "literature",
                "spectral_type": "K",
                "spectral_type_source": "open-exoplanet-catalogue",
                "references": DOYLE,
            },
        ),
        "B": Held(
            "Kepler-16 B",
            {
                "mass": 0.20255,
                "mass_source": "literature",
                "radius": 0.22623,
                "radius_source": "literature",
                "spectral_type": "M",
                "spectral_type_source": "open-exoplanet-catalogue",
                "references": DOYLE,
            },
        ),
    },
)


def _registry(path, systems=SYSTEMS, **kwargs):
    return write_registry(path, _stars(), systems=systems, **kwargs)


def _served(table: pa.Table) -> dict[int, dict]:
    """System rows as the tiles serve them, by ID, with no disk."""
    served = pa.table(
        {f.name: tiles.served_values(f, table[f.name]) for f in SYSTEM.schema}
    )
    return {row["id"]: row | {"disk": None} for row in served.to_pylist()}


def _registry_rows(root) -> dict[int, dict]:
    """The System rows of the registry, as the tiles serve them."""
    with Registry(root).reader() as registry:
        parts = [
            registry.read_table(SYSTEM.slug, region)
            for region in registry.table_regions(SYSTEM.slug)
        ]
    return _served(pa.concat_tables([part for part in parts if part is not None]))


def _place(ra: float, dec: float, parallax: float) -> list:
    """The render position of a Gaia star at the Gaia epoch with a 5σ parallax."""
    distance = 1000 / parallax
    ra, dec = math.radians(ra), math.radians(dec)
    xyz = (
        math.cos(dec) * math.cos(ra),
        math.cos(dec) * math.sin(ra),
        math.sin(dec),
    )
    return [pytest.approx(distance * v, rel=1e-9, abs=1e-9) for v in xyz]


def _render_ids(reader: ExportReader) -> set[int]:
    found: set[int] = set()
    stack = ["r"]
    while stack:
        name = stack.pop()
        found.update(reader.node_ids(name).tolist())
        info = NodeInfo.of(reader.node(name))
        stack += [name + str(k) for k in range(8) if info.child_mask >> k & 1]
    return found


class TestSystemTiles:
    def test_every_table_has_tiles(self):
        assert set(tiles.MAX_ROWS) == {
            table.slug for table in (METADATA, *TABLES, *tiles.EXPORT_TABLES)
        }

    def test_each_node_is_found_with_its_row(self, tmp_path, out):
        built = _registry(tmp_path / "reg")
        report = export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        entry = reader.metadata["tables"]["system"]
        assert entry["number"] == 3 and entry["rows"] == 4
        assert entry["distribution"] == "non-commercial"
        types = {c["name"]: c["type"] for c in entry["columns"]}
        assert types["members"] == types["tree"] == types["sources"] == "list"
        assert types["members.id"] == types["tree.id"] == types["parent"] == "id"
        assert types["members.kind"] == types["sources.item"] == "dict"
        assert types["members.known"] == "list"
        assert types["members.known.item"] == "dict"
        assert types["members.ids"] == "cross_ids"
        assert types["distance_method"] == types["distance_sources.item"] == "dict"
        assert types["distance_sources"] == "list"
        assert types["distance_paper"] == "id"
        names = [c["name"] for c in entry["columns"]]
        assert names.index("members.id") == names.index("members") + 1
        assert report["systems"] == {
            "nodes": 4,
            "points": 1,
            "resolved": 3,
            "roots": 3,
            "member stars": 5,
            "member nodes": 1,
            "entries": 2,
            "held stars": 0,
            "deepest": 1,
            "largest system": 2,
        }

        stored = _registry_rows(built.root)
        for node_id in built.nodes:
            found = reader.lookup(str(node_id))
            assert found is not None
            assert found.rows["system"] == stored[node_id]
            assert found.metadata["mask"] >> 3 & 1
        root = reader.lookup(str(built.nodes[ALPHA_CEN]))
        assert root is not None and set(root.rows) == {"system"}
        assert root.metadata["name"] == "Alpha Centauri"
        assert root.metadata["class"] == "multiple star"
        assert root.metadata["system"] is None
        tree = root.rows["system"]["tree"]
        assert [n["id"] for n in tree] == sorted(built.nodes[:2])
        point = reader.lookup(str(built.nodes[POINT]))
        assert point is not None and set(point.rows) == {"point-source", "system"}
        assert point.metadata["class"] == "binary star"
        assert [m["letter"] for m in point.rows["system"]["members"]] == ["Aa", "Ab"]
        member = reader.lookup(str(built.ids[0]))
        assert member is not None and set(member.rows) == {"point-source"}
        assert member.metadata["system"] == built.nodes[ALPHA_CEN]
        inner = reader.lookup(str(built.nodes[AB]))
        assert inner is not None
        assert inner.metadata["system"] == built.nodes[ALPHA_CEN]

        system = root.rows["system"]
        assert system["distance_method"] == "system-parallax"
        assert system["distance_sources"] == ["gaia-dr4"]
        assert system["distance_paper"] is None
        assert inner.rows["system"]["distance_method"] is None
        assert inner.rows["system"]["distance_sources"] is None
        pair = reader.lookup(str(built.nodes[PAIR]))
        assert pair is not None
        assert pair.rows["system"]["distance_method"] == "system-paper"
        assert pair.rows["system"]["distance_paper"] == built.ids[4]

    def test_no_systems_still_has_the_table(self, tmp_path, out):
        built = write_registry(tmp_path / "reg", random_stars(10, seed=3))
        export_extrasolar(built.root, out, workers=1)
        entry = ExportReader(out / "v1" / "x").metadata["tables"]["system"]
        assert entry["rows"] == 0 and entry["tiles"] == 12

    def test_a_real_ingest_exports_its_systems(self, tmp_path, out, monkeypatch):
        """The System rows of chunk 3's ingest test, through the checks and the
        tiles."""
        from tests.extrasolar.test_systems_ingest import ingest

        root = tmp_path / "registry"
        ingest(root)
        report = export_extrasolar(root, out, workers=1)
        assert report["systems"]["nodes"] == 7
        assert report["systems"]["held stars"] == 2
        reader = ExportReader(out / "v1" / "x")
        for node_id, row in _registry_rows(root).items():
            found = reader.lookup(str(node_id))
            assert found is not None and found.rows["system"] == row


class TestPairOrbitsAndHeldStars:
    """Kepler-16: a point that holds its pair, two held stars and the orbit
    of B about A."""

    @pytest.fixture
    def exported(self, tmp_path, out):
        planets = [planet(KEPLER_STAR, 1, binary_type="P-type")]
        built = _registry(
            tmp_path / "reg", systems=[*SYSTEMS, KEPLER_16], planets=planets
        )
        report = export_extrasolar(built.root, out, workers=1)
        return built, ExportReader(out / "v1" / "x"), report

    def test_the_columns(self, exported):
        _, reader, report = exported
        entry = reader.metadata["tables"]["system"]
        types = {c["name"]: c["type"] for c in entry["columns"]}
        assert types["distance"] == "float64"
        assert types["orbit"] == types["star"] == "list"
        assert types["orbit.first"] == types["orbit.second"] == "int8"
        assert types["orbit.a"] == types["orbit.period"] == "float64"
        assert types["orbit.node_ascending"] == "bool"
        assert types["orbit.phase"] == types["orbit.period_source"] == "dict"
        assert types["orbit.assumed"] == types["orbit.references"] == "list"
        assert types["orbit.assumed.item"] == "dict"
        assert types["star.mass"] == "float32"
        assert types["star.mass_source"] == types["star.references.short"] == "dict"
        assert types["star.references.reference"] == "string"
        names = [c["name"] for c in entry["columns"]]
        at = names.index("orbit")
        assert names[at + 1 : at + 4] == ["orbit.first", "orbit.second", "orbit.a"]
        assert names.index("orbit.references.url") < names.index("star")
        assert report["systems"]["held stars"] == 2
        assert report["systems"]["nodes"] == 7

    def test_the_orbit_of_the_pair(self, exported):
        built, reader, _ = exported
        point = reader.lookup(str(built.nodes[KEPLER]))
        assert point is not None and set(point.rows) == {"point-source", "system"}
        row = point.rows["system"]
        assert row == _registry_rows(built.root)[built.nodes[KEPLER]]
        (orbit,) = row["orbit"]
        assert (orbit["first"], orbit["second"]) == (0, 1)
        assert orbit["period"] == 41.07922 and orbit["node"] == 8.199
        assert orbit["n"] == pytest.approx(360 / 41.07922)
        assert orbit["barycentre"] == 0.227 and orbit["centre"] == "barycentre"
        assert orbit["node_source"] == "gaia-dr4-orbits"
        doyle, gaia = orbit["references"]
        assert doyle == {
            "source": "literature",
            "reference": "doyle_2011",
            "short": "Doyle et al. 2011",
            "title": "Kepler-16: A Transiting Circumbinary Planet (Science 333, 1602)",
            "url": "https://doi.org/10.1126/science.1210923",
        }
        assert gaia["reference"] == "4338096422163308546"
        assert gaia["short"] == citations.GAIA_DR4_PAPER.short
        assert row["star"] is None
        assert row["distance"] == pytest.approx(1000 / 13.3)
        assert [m["kind"] for m in row["members"]] == ["held star", "held star"]

    def test_a_held_star_is_found_with_its_rows(self, exported):
        built, reader, _ = exported
        point = built.nodes[KEPLER]
        held_a = built.held[KEPLER, "A"]
        assert table_of(held_a) == SYSTEM_TABLE
        found = reader.lookup(str(held_a))
        assert found is not None and set(found.rows) == {"system"}
        meta = found.metadata
        assert meta["name"] == "Kepler-16 A" and meta["class"] == "star"
        assert meta["system"] == point and meta["mask"] >> 3 & 1
        row = found.rows["system"]
        assert (row["parent"], row["root"], row["depth"]) == (point, point, 1)
        assert (row["ra"], row["dec"]) == (289.0757, 51.7575)
        assert row["distance"] == pytest.approx(1000 / 13.3)
        assert row["orbit"] is None and row["members"] == []
        (values,) = row["star"]
        assert values["mass"] == pytest.approx(0.6897)
        assert values["spectral_type_source"] == "open-exoplanet-catalogue"
        (cited,) = values["references"]
        assert cited["short"] == "Doyle et al. 2011"
        held_b = reader.lookup(str(built.held[KEPLER, "B"]))
        assert held_b is not None and held_b.metadata["name"] == "Kepler-16 B"
        assert held_b.rows["system"]["star"][0]["teff"] is None
        tree = reader.lookup(str(point)).rows["system"]["tree"]
        assert [(n["id"], n["class"], n["label"]) for n in tree] == [
            (point, "binary star", "AB"),
            (held_a, "star", "A"),
            (built.held[KEPLER, "B"], "star", "B"),
        ]

    def test_the_index_of_the_systems(self, exported):
        built, reader, report = exported
        section = reader.metadata["systems"]
        assert section["index"] == system_index.INDEX_FILE
        assert section["distribution"] == "non-commercial"
        index = reader.system_index()
        point = built.nodes[KEPLER]
        assert index["systems"] == [
            {
                "id": point,
                "name": "Kepler-16",
                "class": "binary star",
                "stars": 2,
                "held": [
                    {"id": built.held[KEPLER, "A"], "name": "Kepler-16 A"},
                    {"id": built.held[KEPLER, "B"], "name": "Kepler-16 B"},
                ],
            }
        ]
        assert report["system_index"]["systems"] == section["systems"] == 1
        assert report["system_index"]["held"] == section["held"] == 2

    def test_planet_roots_and_orbit_roots_are_listed(self, tmp_path, out):
        """α Cen, with a planet around Proxima, and the pair, with an orbit."""
        orbit = drawn.scene(KEPLER_PAIR | {"ra": 120.0, "dec": -30.0}, 10.0)
        pair = Node(SYSTEMS[PAIR].members, orbit=orbit)
        systems = [*SYSTEMS[:PAIR], pair]
        planets = [planet(2, 1, system=("node", ALPHA_CEN))]
        built = _registry(tmp_path / "reg", systems=systems, planets=planets)
        export_extrasolar(built.root, out, workers=1)
        index = ExportReader(out / "v1" / "x").system_index()
        assert [(s["id"], s["name"], s["held"]) for s in index["systems"]] == sorted(
            [
                (built.nodes[ALPHA_CEN], "Alpha Centauri", []),
                (built.nodes[PAIR], f"System {PAIR}", []),
            ]
        )


# A dormant black hole that a paper finds, as `drawn` cites it.
DORMANT = Node(
    (("held", None, "A"), ("held", None, "B")),
    point=10,
    held={
        "A": Held("Point A", {"spectral_type": "G"}, v_mag=13.8),
        "B": Held(
            "Point B",
            {
                "mass": 9.6,
                "mass_source": "literature",
                "class_basis": "confirmed",
                "references": [{"source": "literature", "reference": "casares_2004"}],
            },
            class_="black hole",
        ),
    },
)
# An X-ray binary that is no point: a root at its catalogue place, with no
# primary, that holds its donor and its black hole.
XRAY_ROOT = Node(
    (("held", None, "A"), ("held", None, "B")),
    label="AB",
    name="IGR J18175-1530",
    place=(274.39, -15.5, 4000.0),
    held={
        "A": Held("IGR J18175-1530 A"),
        "B": Held(
            "IGR J18175-1530 B",
            {
                "mass": 6.0,
                "mass_source": "watchdog",
                "class_basis": "confirmed",
                "assumed": ["mass"],
            },
            class_="black hole",
            sources=("watchdog",),
        ),
    },
)
DORMANT_AT, XRAY_AT = len(SYSTEMS), len(SYSTEMS) + 1
XRAY_ROW = {
    "x_ray_binary_source": "watchdog",
    "kind": "low-mass",
    "variability": "transient",
    "orbital_period": 0.323,
    "donor_mass": 0.34,
    "inclination": 51.0,
    "inclination_source": "watchdog",
    "disk_axis": 160.3,
    "disk_axis_error": 1.2,
    "disk_axis_kind": "orbit",
    "disk_axis_references": ["poutanen_2022"],
    "compact_type": "black hole",
    "compact_status": "confirmed",
    "compact_evidence": [
        {"source": "watchdog", "evidence": "class A", "reference": "casares_2004"}
    ],
}
WHITE_DWARF = {
    "pwd": 0.99,
    "teff_h": 12000.0,
    "logg_h": 8.0,
    "mass_h": 0.6,
    "spectral_class": "DA",
    "class_basis": "spectrum",
}


class TestRemnants:
    """An X-ray binary root, a held dormant black hole, a pulsar and a white
    dwarf pass the checks, and each ID is found with its rows."""

    @pytest.fixture
    def exported(self, tmp_path, out):
        built = _registry(
            tmp_path / "reg",
            systems=[*SYSTEMS, DORMANT, XRAY_ROOT],
            pulsars=[pulsar(150.0, 10.0)],
            xray_binaries={("node", XRAY_AT): XRAY_ROW, 20: {"kind": "high-mass"}},
            white_dwarf_fits={11: WHITE_DWARF},
        )
        report = export_extrasolar(built.root, out, workers=1)
        return built, ExportReader(out / "v1" / "x"), report

    def test_the_counts(self, exported):
        _, _, report = exported
        assert report["systems"]["nodes"] == 10
        assert report["systems"]["held stars"] == 4
        assert report["systems"]["roots"] == 5

    def test_the_x_ray_binary_root(self, exported):
        built, reader, _ = exported
        root = built.nodes[XRAY_AT]
        found = reader.lookup(str(root))
        assert found is not None and set(found.rows) == {"system", "x-ray-binary"}
        row = found.rows["system"]
        assert row["primary"] is None and row["parent"] is None
        assert (row["ra"], row["dec"], row["distance"]) == (274.39, -15.5, 4000.0)
        assert found.rows["x-ray-binary"]["compact_type"] == "black hole"
        assert found.metadata["mask"] >> 8 & 1
        hole = reader.lookup(str(built.held[XRAY_AT, "B"]))
        assert hole is not None and hole.metadata["class"] == "black hole"
        assert hole.metadata["system"] == root

    def test_the_disk_of_the_x_ray_binarys_black_hole(self, exported):
        built, reader, _ = exported
        hole = reader.lookup(str(built.held[XRAY_AT, "B"]))
        (disk,) = hole.rows["system"]["disk"]
        assert (disk["state"], disk["inclination"]) == ("quiescent", 51.0)
        assert disk["inner_radius"] == pytest.approx(1e3 * 6.0 * disks.RS_KM)
        assert disk["outer_radius"] == pytest.approx(1.26e6, rel=0.01)
        assert disk["position_angle"] == pytest.approx(70.3)
        assert disk["position_angle_source"] == "orbit"
        assert disk["inclination_source"] == "watchdog"
        # The hole's mass is the middle of a range.
        assert hole.rows["system"]["star"][0]["assumed"] == ["mass"]
        assert disk["assumed"] == ["inner_radius", "outer_radius", "abs_mag"]
        (cited,) = disk["references"]
        assert cited["short"] == "Poutanen et al. 2022"
        assert cited["url"] == "https://arxiv.org/abs/2109.07511"
        types = {
            c["name"]: c["type"] for c in reader.metadata["tables"]["system"]["columns"]
        }
        assert types["disk"] == types["disk.assumed"] == "list"
        assert types["disk.state"] == types["disk.assumed.item"] == "dict"
        assert types["disk.outer_radius"] == "float64"
        donor = reader.lookup(str(built.held[XRAY_AT, "A"]))
        root = reader.lookup(str(built.nodes[XRAY_AT]))
        assert donor.rows["system"]["disk"] is None
        assert root.rows["system"]["disk"] is None

    def test_the_families(self, exported):
        """An X-ray binary is a compact object, a resolved root too, and so
        is its kind; the root is a low-mass transient. A black hole, of the
        root or of the dormant pair, is a compact object, outside stellar
        classification."""
        built, reader, _ = exported
        column = families.column_bit(COMPACT_ROOT)[0]

        def bit(family: str) -> int:
            return families.column_bit(family)[1]

        def published(id_: int) -> int:
            found = reader.lookup(str(id_))
            assert found is not None
            assert not found.metadata["families"]
            return found.metadata[column] & ~bit(COMPACT_ROOT)

        root = (
            bit("x-ray-binary")
            | bit("low-mass-x-ray-binary")
            | bit("soft-x-ray-transient")
        )
        assert published(built.nodes[XRAY_AT]) == root
        point = published(built.ids[20])
        assert point & bit("x-ray-binary") and point & bit("high-mass-x-ray-binary")
        assert not point & bit("low-mass-x-ray-binary")
        hole = bit("black-hole") | bit("stellar-black-hole")
        assert published(built.held[XRAY_AT, "B"]) == hole
        assert published(built.held[DORMANT_AT, "B"]) == hole
        counts = {entry["slug"]: entry for entry in reader.metadata[column]}
        assert counts["x-ray-binary"]["published"] == 2
        assert counts["high-mass-x-ray-binary"]["published"] == 1
        assert counts["stellar-black-hole"]["published"] == 2
        assert counts["x-ray-binary"]["parents"] == [COMPACT_ROOT]
        assert counts["black-hole"]["parents"] == [COMPACT_ROOT]
        assert counts[COMPACT_ROOT]["parents"] == []

    def test_the_dormant_black_hole(self, exported):
        built, reader, _ = exported
        found = reader.lookup(str(built.held[DORMANT_AT, "B"]))
        assert found is not None and found.metadata["class"] == "black hole"
        assert found.rows["system"]["disk"] is None
        (values,) = found.rows["system"]["star"]
        (cited,) = values["references"]
        assert cited["short"] == "Casares et al. 2004"
        tree = reader.lookup(str(built.ids[10])).rows["system"]["tree"]
        assert [n["class"] for n in tree] == ["binary star", "star", "black hole"]

    @pytest.mark.parametrize(
        ("sources", "has_disk"), [("msc", False), ("watchdog", True)]
    )
    def test_a_black_hole_of_another_pair_than_the_x_ray_binary(
        self, tmp_path, out, sources, has_disk
    ):
        """The point of an X-ray binary that holds another pair, such as a
        Gaia orbit with a dark companion: its black hole has no disk, unless
        it is the binary's."""
        held = DORMANT.held["B"]
        assert held.star is not None and DORMANT.point is not None
        hole = replace(held, star={**held.star, "assumed": []}, sources=(sources,))
        point = replace(DORMANT, held={**DORMANT.held, "B": hole})
        built = _registry(
            tmp_path / "reg",
            systems=[*SYSTEMS, point],
            xray_binaries={DORMANT.point: XRAY_ROW},
        )
        export_extrasolar(built.root, out, workers=1)
        found = ExportReader(out / "v1" / "x").lookup(str(built.held[DORMANT_AT, "B"]))
        assert found is not None
        assert (found.rows["system"]["disk"] is not None) == has_disk

    def test_the_held_neutron_star_is_the_x_ray_pulsar(self, tmp_path, out):
        """The root of an accreting millisecond X-ray pulsar is a low-mass
        X-ray binary. Its held neutron star is the pulsar, so the root is
        none."""
        star = Held(
            "IGR J18175-1530 B",
            {"mass": 1.4},
            class_="neutron star",
            sources=("fortin-lmxb",),
        )
        root = replace(XRAY_ROOT, held={**XRAY_ROOT.held, "B": star})
        row = {
            "x_ray_binary_source": "fortin-lmxb",
            "kind": "low-mass",
            "compact_type": "neutron star",
            "spin_period": 0.003,
        }
        built = _registry(
            tmp_path / "reg",
            systems=[*SYSTEMS, DORMANT, root],
            xray_binaries={("node", XRAY_AT): row},
        )
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        column = families.column_bit(COMPACT_ROOT)[0]

        def names(id_: int) -> set[str]:
            found = reader.lookup(str(id_))
            assert found is not None
            return {
                entry["slug"]
                for bit, entry in enumerate(reader.metadata[column])
                if found.metadata[column] >> bit & 1
            }

        assert names(built.nodes[XRAY_AT]) == {
            COMPACT_ROOT,
            "x-ray-binary",
            "low-mass-x-ray-binary",
            "accreting-millisecond-x-ray-pulsar",
        }
        assert names(built.held[XRAY_AT, "B"]) == {
            COMPACT_ROOT,
            "neutron-star",
            "pulsar",
            "x-ray-pulsar",
        }

    def test_the_pulsar_and_the_white_dwarf(self, exported):
        built, reader, _ = exported
        (pulsar_id,) = built.pulsars
        found = reader.lookup(str(pulsar_id))
        assert found is not None and set(found.rows) == {"pulsar-timing"}
        assert found.metadata["class"] == "pulsar"
        white_dwarf = reader.lookup(str(built.ids[11]))
        assert white_dwarf is not None
        assert set(white_dwarf.rows) == {"point-source", "white-dwarf-fit"}
        assert white_dwarf.rows["white-dwarf-fit"]["spectral_class"] == "DA"


class TestTiers:
    def test_the_strictest_tier_of_every_source(self):
        tiers = [wds.DISTRIBUTION, msc.DISTRIBUTION, el_badry.DISTRIBUTION]
        assert tiers == ["open", "open", "open"]
        assert [m.TERMS["distribution"] for m in (wds, msc, el_badry)] == tiers
        assert build.DISTRIBUTION == combined("non-commercial", *tiers)
        assert build.DISTRIBUTION == "non-commercial"


class TestRenderTree:
    def test_a_resolved_system_is_not_drawn_and_a_star_at_its_distance_is(
        self, tmp_path, out
    ):
        built = _registry(tmp_path / "reg")
        report = export_extrasolar(built.root, out, workers=1)
        drawn = _render_ids(ExportReader(out / "v1" / "x"))
        resolved = {built.nodes[k] for k in (AB, ALPHA_CEN, PAIR)}
        assert not drawn & resolved
        assert built.ids[2] in drawn and built.nodes[POINT] in drawn
        assert report["render"]["placed by star-systems"] == 1
        assert drawn == set(built.ids)


def _tampered(change):
    """A tamper hook that changes the rows by node index and Metadata ID."""

    def tamper(system_rows: list[dict], meta_rows: list[dict]) -> None:
        change({n: row for n, row in enumerate(system_rows)}, meta_rows)

    return tamper


def _cycle(rows, _):
    rows[ALPHA_CEN]["parent"] = rows[AB]["id"]
    rows[AB]["members"].append({"id": rows[ALPHA_CEN]["id"], "kind": "system"})


def _two_parents(rows, _):
    rows[PAIR]["members"].append({"id": rows[AB]["id"], "kind": "system"})


def _two_systems(rows, _):
    rows[PAIR]["members"].append({"id": rows[AB]["members"][0]["id"], "kind": "star"})


def _short_tree(rows, _):
    rows[ALPHA_CEN]["tree"] = rows[ALPHA_CEN]["tree"][:1]


def _unlisted(rows, _):
    rows[ALPHA_CEN]["members"] = rows[ALPHA_CEN]["members"][1:]


def _depth(rows, _):
    rows[AB]["depth"] = 4


def _wrong_root(rows, _):
    rows[AB]["root"] = rows[PAIR]["id"]


def _foreign_primary(rows, _):
    rows[PAIR]["primary"] = rows[AB]["primary"]


def _metadata_system(rows, meta):
    star_a = rows[AB]["members"][0]["id"]
    next(row for row in meta if row["id"] == star_a)["system"] = None


def _stray_system(rows, meta):
    lone = next(row for row in meta if row["system"] is None and row["mask"] == 2)
    lone["system"] = rows[PAIR]["id"]


def _unmarked(rows, meta):
    next(row for row in meta if row["id"] == rows[POINT]["id"])["mask"] = 2


class TestChecks:
    """Each broken tree is refused, and the served export stays."""

    @pytest.mark.parametrize(
        ("change", "message"),
        [
            (_cycle, "node in a cycle of parents"),
            (_two_parents, "ID that is a member of two nodes"),
            (_two_systems, "ID that is a member of two nodes"),
            (_short_tree, "root whose tree does not hold its nodes"),
            (_unlisted, "node that its parent does not list"),
            (_depth, "depth that does not count the steps"),
            (_wrong_root, "root that is not the end of the node's parents"),
            (_foreign_primary, "primary outside its node's system"),
            (_metadata_system, "Metadata system that is not the root"),
            (_stray_system, "Metadata system on an ID that no tree holds"),
            (_unmarked, "node without the System bit"),
        ],
    )
    def test_a_broken_tree(self, tmp_path, out, change, message):
        export_extrasolar(_registry(tmp_path / "a").root, out, workers=1)
        served = _files(out / "v1" / "x")
        broken = _registry(tmp_path / "b", tamper=_tampered(change))
        with pytest.raises(ExportRefused, match=message):
            export_extrasolar(broken.root, out, workers=1)
        assert _files(out / "v1" / "x") == served

    def test_a_member_that_is_not_live(self, tmp_path, out):
        retired = _registry(tmp_path / "reg", retired=[2])
        with pytest.raises(ExportRefused, match="no live Metadata row"):
            export_extrasolar(retired.root, out, workers=1)

    def test_a_served_system_id_keeps_the_rule_of_every_id(self, tmp_path, out):
        export_extrasolar(_registry(tmp_path / "a").root, out, workers=1)
        dropped = _registry(tmp_path / "b", systems=SYSTEMS[:PAIR])
        with pytest.raises(ExportRefused, match="served ID missing"):
            export_extrasolar(dropped.root, out, workers=1)

        def relabel(_, meta):
            for row in meta:
                for item in row["cross_ids"] or []:
                    if item["catalogue"] == "star-system":
                        item["catalogue_id"] += "x"

        changed = _registry(tmp_path / "c", tamper=relabel)
        with pytest.raises(ExportRefused, match="served ID lost catalogue ids"):
            export_extrasolar(changed.root, out, workers=1)


class TestMetadataCheck:
    def test_a_unit_with_no_rows(self):
        """A unit of Metadata regions with no rows, where a tree holds IDs."""
        refs = Refs(np.array([7, 9]), np.array([0, 7]), np.array([True, False]))
        problems = check_metadata(refs, METADATA.schema.empty_table())
        assert dict(problems.counts) == {
            "node or member star with no live Metadata row": 2
        }
        assert problems.examples["node or member star with no live Metadata row"] == [
            "7",
            "9",
        ]


class TestUnits:
    """The Metadata units take the refs and the names of their regions."""

    REGIONS = (5, 0, 2, 5, 7, 1)
    UNITS = ((0, 1), (2,), (3, 4), (5, 6, 7))

    def ids(self) -> np.ndarray:
        return np.array(
            [encode(n + 1, 1, region_cells(r)[0]) for n, r in enumerate(self.REGIONS)]
        )

    def test_the_positions_of_each_run_of_regions(self):
        found = unit_positions(self.ids(), list(self.UNITS))
        assert [at.tolist() for at in found] == [[1, 5], [2], [], [0, 3, 4]]

    def test_the_refs_of_each_unit(self):
        ids = self.ids()
        refs = Refs(ids, np.arange(6), np.array([True, False] * 3))
        found = refs_by_unit(refs, list(self.UNITS))
        assert [part.id.tolist() for part in found] == [
            ids[at].tolist() for at in ([1, 5], [2], [], [0, 3, 4])
        ]
        assert found[3].system.tolist() == [0, 3, 4]
        assert found[3].node.tolist() == [True, False, True]


class TestPlanetFiles:
    def test_hosts_and_keys_of_star_systems(self, tmp_path, out):
        planets = [
            # Around Proxima, in the file of α Cen.
            planet(2, 1, system=("node", ALPHA_CEN)),
            # Around both stars of the point.
            planet(3, 1, binary_type="P-type"),
            # Around both stars of the resolved pair.
            planet(("node", PAIR), 1, system=("node", PAIR), binary_type="P-type"),
        ]
        built = _registry(tmp_path / "reg", planets=planets)
        report = export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        index = {host["id"]: host for host in reader.planet_index()["hosts"]}
        alpha, pair = built.nodes[ALPHA_CEN], built.nodes[PAIR]
        assert set(index) == {built.ids[2], built.ids[3], pair}
        assert index[built.ids[2]]["system"] == alpha
        assert index[built.ids[3]]["system"] == built.ids[3]

        system = reader.system(alpha)
        assert [host["id"] for host in system["hosts"]] == [alpha, built.ids[2]]
        key = system["hosts"][0]
        assert key["planets"] == [] and key["name"] == "Alpha Centauri"
        assert key["class"] == "multiple star" and key["placement"] is None
        # The place of α Cen A, the primary point of α Cen.
        assert key["position"] == _place(219.902, -60.834, 750.0)
        assert key["distance"] == pytest.approx(1000 / 750.0)
        assert list(key) == list(system["hosts"][1])
        proxima = system["hosts"][1]
        assert proxima["placement"] == "star-systems"

        circumbinary = reader.system(pair)
        (host,) = circumbinary["hosts"]
        assert host["id"] == pair and host["planets"] == [1]
        assert host["epoch"] == render.EPOCH and host["class"] == "binary star"
        # Not drawn as a star, but at its primary's place.
        assert host["placement"] is None
        assert host["position"] == _place(120.0, -30.0, 5.0)
        assert host["distance"] == pytest.approx(200.0)
        assert reader.planet(pair, 1) is not None
        assert index[pair]["position"] == host["position"]
        assert report["planets"]["resolved system placed at one of its points"] == 2

    def test_a_resolved_host_without_a_drawn_primary(self, tmp_path, out):
        """The pair takes the place of its first member point that the render
        tree draws, which is in another region of the sky."""
        stars = [
            star(120.0, -30.0, 5.0, 9.0, snr=3),
            star(135.0, -30.0, 20.0, 9.5),
            *random_stars(30, seed=31),
        ]
        systems = [Node((("star", 0, "A"), ("star", 1, "B")))]
        planets = [planet(("node", 0), 1, system=("node", 0), binary_type="P-type")]
        built = write_registry(
            tmp_path / "reg", stars, systems=systems, planets=planets
        )
        (pair,) = built.nodes
        regions = region_of(cell_of(np.array([pair, built.ids[1]])))
        assert regions[0] != regions[1]
        export_extrasolar(built.root, out, workers=1)
        reader = ExportReader(out / "v1" / "x")
        drawn = _render_ids(reader)
        assert built.ids[0] not in drawn and pair not in drawn
        (host,) = reader.system(pair)["hosts"]
        assert host["placement"] is None
        assert host["position"] == _place(135.0, -30.0, 20.0)
        assert host["distance"] == pytest.approx(50.0)
        (entry,) = reader.planet_index()["hosts"]
        assert entry["id"] == pair and entry["position"] == host["position"]

    def test_a_host_keyed_by_another_star_than_its_root(self, tmp_path, out):
        planets = [planet(2, 1)]
        built = _registry(tmp_path / "reg", planets=planets)
        with pytest.raises(ExportRefused, match="not keyed by its root"):
            export_extrasolar(built.root, out, workers=1)

    def test_a_file_keyed_by_a_star_that_is_not_its_root(self, tmp_path, out):
        """A host in no star system, in the file of Proxima, a star of α Cen."""
        built = _registry(tmp_path / "reg", planets=[planet(6, 1, system=2)])
        with pytest.raises(ExportRefused, match="not keyed by its root"):
            export_extrasolar(built.root, out, workers=1)

    def test_every_host_off_its_root_is_counted(self, tmp_path, out):
        """The count holds more hosts than the examples."""
        systems = [
            Node((("star", 2 * n, "A"), ("star", 2 * n + 1, "B"))) for n in range(12)
        ]
        planets = [planet(n, 1) for n in range(24)]
        built = write_registry(
            tmp_path / "reg",
            random_stars(30, seed=31),
            systems=systems,
            planets=planets,
        )
        with pytest.raises(ExportRefused, match="not keyed by its root: 24 "):
            export_extrasolar(built.root, out, workers=1)
