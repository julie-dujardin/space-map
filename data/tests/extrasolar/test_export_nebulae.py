"""Tests for the nebulae of the extrasolar export: their trees `mw/nebula` and
`gx/nebula`, the Extended tiles, the census and the shape files."""

import dataclasses
import gzip
import math
import pickle

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.emission import build as emission_build
from space_map_data.emission import lines
from space_map_data.export.extrasolar import (
    build,
    nebulae,
    render,
    shapes,
    skycultures,
)
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.extrasolar.reader import ExportReader, NodeInfo
from space_map_data.extrasolar import ids
from space_map_data.extrasolar.nebulae.shapes import build as shape_build
from space_map_data.extrasolar.nebulae.shapes import format, sources
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.tables import EXTENDED_TABLE, REDSHIFT_TABLE
from space_map_data.skycultures.deep_sky import Place
from space_map_data.skycultures.licences import NON_COMMERCIAL, OPEN
from space_map_data.skycultures.resolve import deep_sky_ids
from tests.extrasolar.export_registry import (
    galaxy,
    nebula,
    random_stars,
    write_registry,
)

LMC_DISTANCE = 49_590.0
GALAXIES = [
    galaxy(266.4, -29.0, 8277.0, key="milky-way", name="Milky Way", w1=-8.0),
    galaxy(80.9, -69.8, LMC_DISTANCE, key="lmc", name="LMC", parent=("galaxy", 0)),
]
HASH_ID = "8"
NEBULAE = [
    # 0: a bipolar planetary nebula of the Milky Way with a size and a surface
    # brightness.
    nebula(
        30.0,
        10.0,
        1000.0,
        class_="planetary nebula",
        axes=(60.0, 40.0),
        angle=30.0,
        frew=(-3.0, 50.0, 30.0, 0.2),
        parent=0,
        xids=[("hash", "v163", HASH_ID), ("simbad", "oid", "42")],
    )
    | {"morphology": "B"},
    # 1: a filled-centre remnant with no distance.
    nebula(40.0, 12.0, None, class_="supernova remnant", axes=(600.0, 600.0))
    | {"morphology": "filled?"},
    # 2: an H II region of the LMC.
    nebula(
        81.0,
        -69.7,
        LMC_DISTANCE,
        axes=(120.0, 120.0),
        parent=1,
        xids=[("wise-hii", "v3.0", "G279.4-32.6"), ("simbad", "oid", "43")],
    ),
    # 3: a dark nebula of no galaxy with no size.
    nebula(60.0, 25.0, 150.0, class_="dark nebula"),
    # 4: a part of the planetary nebula, with no distance of its own.
    {**nebula(30.01, 10.0, None, class_="planetary nebula"), "_parent": ("nebula", 0)},
    # 5: a bipolar candidate planetary nebula.
    nebula(35.0, 15.0, None, class_="planetary nebula")
    | {"morphology": "B", "status": "candidate"},
]
SHAPE_DISTANCE = 2000.0
PAPER = "Smith 2020, ApJ 1, 2, doi 10.1/smith"


def _shape(
    key: str, depth_scales: bool, extinction: dict | None = None
) -> format.Shape:
    header = {
        "key": key,
        "kind": "measured",
        "source": "Martin, Milisavljevic & Drissen 2021, MNRAS 502, 1864",
        "data": "https://github.com/thomasorb/M1_paper (3dmap_XYZflux.fits)",
        "licence": {"id": "GPL-3.0", "source": "https://example.org", "text": "GPL"},
        "reference_distance_pc": SHAPE_DISTANCE,
        "depth_scales_with_distance": depth_scales,
        "lighting": "emission",
        "extinction": extinction,
        "role": "whole",
    }
    covariance = np.diag([1.0, 4.0, 9.0])[None].repeat(2, axis=0)
    total = {
        "flux_cgs": 1e-11,
        "observed": True,
        **sources.cited(PAPER),
    }
    return format.Shape(
        header,
        np.array([[1.0, 2.0, 3.0], [-1.0, 0.0, 0.5]]),
        covariance,
        np.array([[0.25, 0.25], [0.75, 0.75]]),
        [
            {"id": "halpha", "lines": ["halpha"], "total": total},
            {"id": "nii", "lines": ["nii_6548", "nii_6584"], "total": None},
        ],
    )


def _fitted(only=None, catalogued=False):
    # "twin" is a second shape of the planetary nebula.
    for key, hash_id in (("pn", HASH_ID), ("lost", "9999"), ("twin", HASH_ID)):
        entry = {
            "key": key,
            "source": "martin-2021-crab",
            "identity": {
                "hash": {"id": int(hash_id), "png": "x", "name": key},
                "names": [f"PN {key}"],
            },
        }
        yield None, entry, [(f"{key}.nebs", _shape(key, depth_scales=False))]


@pytest.fixture
def exported(tmp_path, monkeypatch):
    built = write_registry(
        tmp_path / "reg",
        random_stars(10, seed=4),
        galaxies=GALAXIES,
        nebulae=NEBULAE,
    )
    monkeypatch.setattr(build, "home_galaxy", lambda _registry: built.galaxies[0])
    monkeypatch.setattr(shape_build, "fitted", _fitted)
    out = tmp_path / "out"
    report = export_extrasolar(built.root, out, workers=1)
    return built, ExportReader(out / "v1" / "x"), report


def _hit(reader: ExportReader, id_: int, distance: float, tree) -> tuple[str, int]:
    row = reader.row("extended", id_)
    assert row is not None
    ra, dec = math.radians(row["ra"]), math.radians(row["dec"])
    unit = np.array(
        [math.cos(dec) * math.cos(ra), math.cos(dec) * math.sin(ra), math.sin(dec)]
    )
    scale = 1e-6 if tree is nebulae.GX_TREE else 1.0
    hit = reader.find_render(id_, tuple(distance * scale * unit), tree)
    assert hit is not None
    return hit


def _render(reader: ExportReader, id_: int, distance: float, tree) -> dict:
    hit = _hit(reader, id_, distance, tree)
    node = reader.node(hit[0], tree)
    names = ("range", "mag", "size", "minor", "angle", "class")
    return {c: node.numpy(c)[hit[1]] for c in names}


class TestRows:
    def test_the_brightness_is_the_light_of_frews_surface_brightness(self):
        # Frew's axes, not the drawn ones, are what S0 was computed from.
        table = pa.table(
            {
                "major_axis": pa.array([600.0, 60.0], pa.float32()),
                "minor_axis": pa.array([400.0, 40.0], pa.float32()),
                "log_halpha_surface_brightness": pa.array([-3.0, -3.0], pa.float32()),
                "halpha_surface_major_axis": pa.array([60.0, None], pa.float32()),
                "halpha_surface_minor_axis": pa.array([40.0, None], pa.float32()),
                "adopted_distance": [1000.0, 1000.0],
            }
        )
        mag = nebulae.magnitude(table)
        assert np.isnan(mag[1])
        theta2 = (30.0 * nebulae.ARCSEC) * (20.0 * nebulae.ARCSEC)
        luminosity = 1e-3 * np.pi * theta2 * 4 * np.pi * (1000.0 * lines.PC_CM) ** 2
        expected = -2.5 * np.log10(lines.luminosity_to_display(luminosity))
        assert mag[0] == pytest.approx(expected)

    def test_a_circle_takes_its_radius_else_its_area(self):
        table = pa.table(
            {
                "major_axis": pa.array([None, None], pa.float32()),
                "minor_axis": pa.array([None, None], pa.float32()),
                "radius": pa.array([10.0, None], pa.float32()),
                "area": pa.array([None, np.pi], pa.float32()),
            }
        )
        major, minor = nebulae.semi_axes(table)
        assert np.allclose(major / nebulae.ARCSEC, [10.0, 3600.0])
        assert np.allclose(minor, major)

    def test_light_shows_as_a_point_unless_its_surface_is_too_faint(self):
        mag = np.array([0.0, 0.0, 0.0])
        major = np.array([np.nan, 0.01, 1e4])
        found = nebulae.lit_range(mag, major, major)
        point = 10.0 * 10 ** (nebulae.LIGHT_LIMIT_MAG / 5)
        assert found[:2] == pytest.approx([point, point])
        assert np.isnan(found[2])
        assert np.isnan(nebulae.lit_range(np.array([np.nan]), major[:1], major[:1]))


def test_a_tree_copied_into_a_worker_takes_the_nebulae_of_its_galaxy():
    home = ids.encode(1, REDSHIFT_TABLE, 0)
    lmc = ids.encode(2, REDSHIFT_TABLE, 0)
    table = pa.table(
        {
            "id": [1, 2],
            "parent": [home, lmc],
            "adopted_distance": [1000.0, LMC_DISTANCE],
            "ra": [10.0, 80.0],
            "dec": [20.0, -69.0],
            "class": ["H II region", "H II region"],
            "name": ["Milky Way's", "the LMC's"],
            "position_angle": [None, None],
            "major_axis": [60.0, 60.0],
            "minor_axis": [40.0, 40.0],
            "radius": pa.array([None, None], pa.float32()),
            "area": pa.array([None, None], pa.float32()),
            "log_halpha_surface_brightness": pa.array([None, None], pa.float32()),
            "halpha_surface_major_axis": pa.array([None, None], pa.float32()),
            "halpha_surface_minor_axis": pa.array([None, None], pa.float32()),
        }
    )
    for tree, own in ((nebulae.MW_TREE, 1), (nebulae.GX_TREE, 2)):
        found, _names, _counts = nebulae.tree_rows(
            table, home, pickle.loads(pickle.dumps(tree))
        )
        assert found["id"].tolist() == [own]


def test_a_nebula_cites_each_known_work_once():
    tylenda = "2003A&A...405..627T"
    values = {name: [None, None] for name in nebulae.CITED_COLUMNS}
    values["axes_reference"] = [f"{tylenda};2008PhDT.......109F", None]
    values["sky_shape_source"] = ["acker-1992", None]
    values["halpha_reference"] = [tylenda, None]
    values["adopted_reference"] = ["Anderson & Bania (2009a)", None]
    found, unresolved = nebulae.cited(pa.table(values))
    # A bibcode with no work is counted; the catalogue's own words are shown.
    assert unresolved == {"2008PhDT.......109F": 1}
    assert found == [
        [
            {
                "source": "acker-1992",
                "reference": tylenda,
                "short": "Tylenda et al. 2003",
                "title": "Angular dimensions of planetary nebulae (A&A 405, 627)",
                "url": "https://doi.org/10.1051/0004-6361:20030645",
            }
        ],
        None,
    ]


class TestFamilies:
    """A nebula is in the family of its class, of its morphology, and above."""

    @staticmethod
    def _rows(classes: list, morphologies: list, parents: list | None = None):
        parents = parents or [None] * len(classes)
        return pa.table(
            {
                "class": pa.array(classes, pa.string()),
                "morphology": pa.array(morphologies, pa.string()),
                "parent": pa.array(parents, pa.int64()),
            }
        )

    def _families(
        self, cls: str | None, morphology: str | None = None, parent: int | None = None
    ) -> set[str]:
        rows = self._rows([cls], [morphology], [parent])
        (mask,) = nebulae.family_masks(rows).tolist()
        return {f for n, f in enumerate(nebulae.FAMILIES) if mask >> n & 1}

    @pytest.mark.parametrize(
        ("cls", "families"),
        [
            ("planetary nebula", {"planetary"}),
            ("supernova remnant", {"supernova-remnant"}),
            ("H II region", {"h-ii-region", "diffuse"}),
            ("reflection nebula", {"reflection", "diffuse"}),
            ("dark nebula", {"dark", "diffuse"}),
            ("molecular cloud", {"molecular-cloud"}),
            ("Herbig-Haro object", {"herbig-haro-object"}),
            ("protoplanetary nebula", {"protoplanetary"}),
            # Wikidata has no topic of a symbiotic nebula.
            ("symbiotic nebula", set()),
            # A bright nebula whose catalogue names no kind.
            ("nebula", {"diffuse"}),
            (None, set()),
        ],
    )
    def test_each_class_has_its_family(self, cls, families):
        assert self._families(cls) == families

    def test_hash_class_b_is_a_bipolar_nebula(self):
        assert self._families("planetary nebula", "B") == {"bipolar", "planetary"}
        assert self._families("planetary nebula", "E") == {"planetary"}

    @pytest.mark.parametrize(
        "morphology", ["filled", "filled?", "composite", "composite?"]
    )
    def test_a_filled_or_composite_remnant_is_a_pulsar_wind_nebula(self, morphology):
        assert self._families("supernova remnant", morphology) == {
            "pulsar-wind",
            "supernova-remnant",
        }

    def test_a_shell_or_another_class_has_no_sub_family(self):
        assert self._families("supernova remnant", "shell") == {"supernova-remnant"}
        # Sharpless's forms and HASH's classes name no family of another class.
        assert self._families("H II region", "B") == {"h-ii-region", "diffuse"}
        assert self._families("planetary nebula", "filled") == {"planetary"}
        # A bipolar nebula of HASH's other classes is no bipolar planetary.
        assert self._families("protoplanetary nebula", "B") == {"protoplanetary"}

    def test_a_part_of_a_nebula_is_in_no_family(self):
        whole = ids.encode(1, EXTENDED_TABLE, 0)
        assert self._families("supernova remnant", parent=whole) == set()
        # A nebula in a galaxy is no part.
        galaxy = ids.encode(1, REDSHIFT_TABLE, 0)
        assert self._families("H II region", parent=galaxy) == {
            "h-ii-region",
            "diffuse",
        }

    def test_the_counts_follow_the_bits(self):
        masks = nebulae.family_masks(
            self._rows(
                ["planetary nebula", "planetary nebula", "dark nebula"],
                ["B", None, None],
            )
        )
        counts = dict(zip(nebulae.FAMILIES, nebulae.family_counts(masks).tolist()))
        assert counts["planetary"] == 2
        assert counts["bipolar"] == 1
        assert counts["diffuse"] == counts["dark"] == 1
        assert counts["supernova-remnant"] == 0


def test_a_nebula_node_keeps_its_own_quota():
    tree = dataclasses.replace(nebulae.MW_TREE, rows_per_node=2)
    # One cell.
    keys = np.zeros(3, np.uint64)
    ranges = np.array([10.0, 30.0, 20.0], np.float32)
    node_of, nodes = render.assign(tree, keys, ranges)
    root = nodes[0]
    assert set(np.flatnonzero(node_of == 0)) == {1, 2}
    assert (root.min_range, root.max_range) == (20.0, 30.0)
    assert root.child_range[root.child_mask.bit_length() - 1] == 10.0


class TestExport:
    def test_a_nebula_draws_in_the_tree_of_its_galaxy(self, exported):
        built, reader, _ = exported
        pn = _render(reader, built.nebulae[0], 1000.0, nebulae.MW_TREE)
        assert pn["class"] == nebulae.CLASSES["planetary nebula"]
        assert pn["size"] == pytest.approx(1000.0 * 30.0 * nebulae.ARCSEC, rel=1e-5)
        assert pn["minor"] == pytest.approx(1000.0 * 20.0 * nebulae.ARCSEC, rel=1e-5)
        assert pn["angle"] == pytest.approx(30.0)
        assert np.isfinite(pn["mag"])
        assert pn["mag"] * 1024 == round(pn["mag"] * 1024)
        lmc = _render(reader, built.nebulae[2], LMC_DISTANCE, nebulae.GX_TREE)
        assert lmc["class"] == nebulae.CLASSES["H II region"]
        assert np.isnan(lmc["mag"])
        # Unlit: the range is where its label shows.
        label = lmc["size"] / math.tan(math.radians(nebulae.LABEL_RADIUS_DEG))
        assert lmc["range"] == pytest.approx(label, rel=1e-5)
        dark = _render(reader, built.nebulae[3], 150.0, nebulae.MW_TREE)
        assert dark["range"] == pytest.approx(nebulae.FLOOR_RANGE_PC)

    def test_a_nebula_node_names_its_rows_and_the_star_nodes_hold_none(self, exported):
        built, reader, _ = exported
        tree = nebulae.MW_TREE
        token = reader.metadata["trees"][tree.name]["token"]
        name, row = _hit(reader, built.nebulae[0], 1000.0, tree)
        ids = reader.read(render.ids_path(tree, name), token)
        assert ids.column("name").to_pylist()[row] == "nebula 0"
        node = reader.node(name, tree)
        assert NodeInfo.of(node).max_range == pytest.approx(node.numpy("range").max())
        assert "colour" not in node.columns
        # The star tree is as a deployed client reads it.
        stars = reader.node("r")
        assert len(stars.info) == render.NODE_INFO.size == 80
        assert not np.isin(stars.numpy("class"), list(nebulae.CLASSES.values())).any()
        assert [c["name"] for c in reader.tree["id_columns"]] == ["id"]

    def test_a_nebula_lists_its_parts(self, exported):
        built, reader, _ = exported
        whole = reader.row("extended", built.nebulae[0])
        assert whole["parts"] == [built.nebulae[4]]
        assert reader.row("extended", built.nebulae[3])["parts"] is None

    def test_each_nebula_has_its_families_and_the_metadata_counts_them(self, exported):
        built, reader, _ = exported
        listed = reader.metadata["nebula_families"]
        bits = [entry["slug"] for entry in listed]
        assert bits == list(nebulae.FAMILIES)

        def families(at: int) -> set[str]:
            mask = reader.row("extended", built.nebulae[at])["nebula_families"]
            return {f for n, f in enumerate(bits) if mask >> n & 1}

        assert families(0) == {"planetary", "bipolar"}
        assert families(1) == {"supernova-remnant", "pulsar-wind"}
        assert families(2) == {"h-ii-region", "diffuse"}
        assert families(3) == {"dark", "diffuse"}
        # A part counts in its whole alone.
        assert families(4) == set()
        # A candidate is in the families of its class.
        assert families(5) == {"planetary", "bipolar"}
        counts = {entry["slug"]: entry for entry in listed}
        assert counts["planetary"]["published"] == 2
        assert counts["bipolar"]["published"] == 2
        assert counts["diffuse"]["published"] == 2
        assert counts["pulsar-wind"] == {
            "slug": "pulsar-wind",
            "wikidata": ["Q1810024"],
            "parents": ["supernova-remnant"],
            "published": 1,
            "estimated": 0,
        }
        assert counts["molecular-cloud"]["published"] == 0
        columns = reader.metadata["tables"]["extended"]["columns"]
        assert {c["name"]: c["type"] for c in columns}["nebula_families"] == "uint64"

    def test_a_nebula_with_no_distance_draws_nowhere(self, exported):
        built, reader, report = exported
        assert reader.row("extended", built.nebulae[1]) is not None
        trees = report["nebula_trees"]
        assert trees["mw/nebula"]["render"]["rendered: nebula"] == 2
        assert trees["gx/nebula"]["render"]["rendered: nebula"] == 1
        assert "rendered: nebula" not in report["render"]

    def test_the_metadata_has_the_table_the_classes_and_the_census(self, exported):
        _, reader, _ = exported
        metadata = reader.metadata
        assert metadata["tables"]["extended"]["distribution"] == NON_COMMERCIAL
        trees = metadata["trees"]
        assert trees["mw"]["classes"] == {"star": 1, "star_cluster": 3}
        entry = trees["mw/nebula"]
        assert entry["classes"]["supernova_remnant"] == 5
        assert entry["classes"]["other_nebula"] == 11
        assert "nebula" not in entry["classes"]
        assert entry["node"] == "mw/nebula/node/{name}.bin.gz"
        assert entry["node_rows"] == nebulae.NODE_ROWS
        assert "range_limit_mag" not in entry
        assert {c["name"] for c in entry["columns"]} >= {"minor", "angle"}
        assert [c["name"] for c in entry["id_columns"]] == ["id", "name"]
        assert trees["gx/nebula"]["units"] == "Mpc"
        assert metadata["objects"]["nebula"]["count"] == len(NEBULAE)
        assert metadata["objects"]["nebula"]["size_bytes"] > 0
        cited = {c.get("citation") for c in metadata["credits"]}
        assert "Parker, Bojičić & Frew 2016, J. Phys. Conf. Ser. 728, 032008" in cited
        assert "Ferrand & Safi-Harb 2012, Adv. Space Res. 49, 1313" in cited
        openngc = next(c for c in metadata["credits"] if c["name"] == "OpenNGC")
        assert openngc["license"] == "CC BY-SA 4.0"
        assert openngc["key"] == "openngc"
        # A catalogue of Extended's groups serves what its rows count; one that
        # only links a nebula serves the nebulae.
        served = {c.get("key"): c["objects"] for c in metadata["credits"]}
        assert served["openngc"] == []
        assert served["snrcat"] == ["nebula"]
        keys = {c.get("key") for c in metadata["credits"]}
        assert {"hash", "green-2024", "frew-2016"} <= keys
        sources = [c["source"] for c in metadata["credits"]]
        assert len(sources) == len(set(sources))

    def test_a_shape_is_scaled_to_its_nebula_and_pointed_at(self, exported):
        built, reader, _ = exported
        section = reader.metadata["shapes"]
        assert section["shapes"] == 1
        # GPL-3 is open; the scale is Extended's distance.
        assert section["distribution"] == NON_COMMERCIAL
        assert build._catalogue_tier("martin-2021-crab") == OPEN
        path = section["path"].format(file="pn.nebs")
        shape = format.decode(gzip.decompress((reader.root / path).read_bytes()))
        assert shape.header["token"] == section["token"]
        assert shape.header["id"] == built.nebulae[0]
        assert shape.header["reference_distance_pc"] == 1000.0
        assert shape.header["scaled_from_pc"] == SHAPE_DISTANCE
        source = _shape("pn", depth_scales=False)
        scale = np.array([0.5, 0.5, 1.0])
        assert np.allclose(shape.centres, source.centres * scale)
        assert np.allclose(np.diagonal(shape.covariances[0]), [0.25, 1.0, 9.0])
        assert section["index"] == [{"id": built.nebulae[0], "file": "pn.nebs"}]
        assert (
            section["lines"]["halpha"]["display_per_cgs"] == lines.G_PER_CGS["halpha"]
        )
        assert section["sprite_lines"] == lines.RATIO
        assert not (reader.root / "shapes" / "lost.nebs.gz").exists()
        row = reader.row("extended", built.nebulae[0])
        assert row is not None
        assert (row["shape_file"], row["shape_kind"]) == ("pn.nebs", "measured")
        other = reader.row("extended", built.nebulae[2])
        assert other is not None and other["shape_file"] is None
        credits = reader.metadata["credits"]
        (credit,) = (c for c in credits if c["name"].startswith("3D"))
        assert credit["name"] == "3D shape of PN pn (measured)"
        assert credit["license"] == "GPL-3.0"
        assert credit["organisation"] == "Martin, Milisavljevic & Drissen 2021"
        # The paper of the total; Frew's extinction has the catalogue's credit.
        (light,) = (c for c in credits if c["name"].startswith("Light"))
        assert light == {
            "name": "Light of the 3D shape of PN pn",
            "organisation": "Smith 2020",
            "source": "https://doi.org/10.1/smith",
            "citation": PAPER,
            "kind": "paper",
            "objects": ["nebula"],
        }

    def test_a_shape_takes_the_extinction_of_frew_where_its_source_states_none(
        self, exported
    ):
        _, reader, _ = exported
        path = reader.metadata["shapes"]["path"].format(file="pn.nebs")
        shape = format.decode(gzip.decompress((reader.root / path).read_bytes()))
        assert shape.header["extinction"]["ebv"] == 0.2
        assert "Frew, Parker & Bojičić 2016" in shape.header["extinction"]["citation"]
        (frew,) = shape.header["extinction"]["works"]
        assert frew["short"] == "Frew, Parker & Bojičić 2016"
        a = lines.K_LINE["halpha"] * shapes.R_V * 0.2
        total = shape.bands[0]["total"]
        assert total["flux_cgs"] == pytest.approx(1e-11 * 10 ** (0.4 * a))
        assert total["extinction_mag"] == pytest.approx(a, abs=1e-3)
        assert total["observed"] is False
        assert shape.bands[1]["total"] is None

    def test_one_nebula_has_one_shape(self, caplog, exported):
        _, reader, _ = exported
        assert not (reader.root / "shapes" / "twin.nebs.gz").exists()
        logged = [r.getMessage() for r in caplog.get_records("setup")]
        assert "shape twin: a second shape of its nebula, left out" in logged


class TestExtinction:
    """A shape's totals lose the extinction its source states."""

    def test_each_way_of_stating_it_gives_a0(self):
        assert shapes.a0_of({"a_v": 3.0}) == 3.0
        # A stated E(B-V) is the nebula's own colour excess, at R_V 3.1 or its own.
        assert shapes.a0_of({"ebv": 1.0}) == 3.1
        assert shapes.a0_of({"ebv": 1.0, "r_v": 4.0}) == 4.0
        # c(H-beta) is the log10 of the extinction at H-beta.
        a_hbeta = shapes.a0_of({"c_hbeta": 0.4}) * lines.K_LINE["hbeta"]
        assert a_hbeta == pytest.approx(1.0)

    def test_a_band_takes_the_mean_curve_of_its_lines(self):
        source = _shape(
            "x", depth_scales=False, extinction={"a_v": 1.0, "citation": "c"}
        )
        nii = {"flux_cgs": 1.0, "observed": True, "citation": "c"}
        source.bands[1]["total"] = nii
        shape = shapes.dereddened(source, source.header["extinction"])
        k = (lines.K_LINE["nii_6548"] + lines.K_LINE["nii_6584"]) / 2
        assert shape.bands[1]["total"]["flux_cgs"] == pytest.approx(10 ** (0.4 * k))
        assert shape.header["extinction"] == {"a_v": 1.0, "citation": "c", "a0": 1.0}
        assert source.bands[1]["total"] is nii

    def test_with_none_the_totals_stay_observed(self):
        source = _shape("x", depth_scales=False)
        assert shapes.dereddened(source, None) is source


class TestHalpha:
    """A shape with H-beta and no H-alpha takes Frew's H-alpha flux."""

    @staticmethod
    def _hbeta(regions: bool = False) -> format.Shape:
        source = _shape("x", depth_scales=False)
        header = {**source.header, "assumes": ["a note"]}
        if regions:
            header["regions"] = [
                {"region": 0, "file": "x-0", "coarse": [0, 1], "share": [0.25]}
            ]
        total = {"flux_cgs": 1e-12, "observed": False, "citation": "Acker"}
        return format.Shape(
            header,
            source.centres,
            source.covariances,
            source.shares[:, :1],
            [{"id": "hbeta", "lines": ["hbeta"], "total": total}],
        )

    def test_its_h_alpha_band_follows_the_h_beta_shares(self):
        frew = sources.work("Frew 2016, Table A4")
        shape = shapes.with_halpha(self._hbeta(regions=True), 3e-11, frew)
        hbeta, halpha = shape.bands
        assert halpha == {
            "id": "halpha",
            "lines": ["halpha"],
            "follows": "hbeta",
            "total": {
                "flux_cgs": 3e-11,
                "observed": False,
                # The flux is ours; the work gives S0 and the axes.
                "citation": "our S0 π θ² from the surface brightness S0 and the "
                "axes in Frew 2016, Table A4",
                "works": [frew],
                "source": "frew-2016",
            },
        }
        assert hbeta["total"]["flux_cgs"] == 1e-12
        assert np.array_equal(shape.shares[:, 1], shape.shares[:, 0])
        assert shape.header["regions"][0]["share"] == [0.25, 0.25]
        assert shape.header["assumes"] == ["a note", shapes.HALPHA_ASSUMES]
        assert format.decode(format.encode(shape)).bands == shape.bands

    def test_a_shape_with_h_alpha_or_no_flux_keeps_its_bands(self):
        with_halpha = _shape("x", depth_scales=False)
        frew = sources.work("Frew 2016")
        assert shapes.with_halpha(with_halpha, 3e-11, frew) is with_halpha
        hbeta = self._hbeta()
        assert shapes.with_halpha(hbeta, np.nan, frew) is hbeta

    def test_the_flux_is_the_light_of_the_render_row(self):
        table = pa.table(
            {
                "log_halpha_surface_brightness": pa.array([-3.0], pa.float32()),
                "halpha_surface_major_axis": pa.array([60.0], pa.float32()),
                "halpha_surface_minor_axis": pa.array([40.0], pa.float32()),
                "adopted_distance": [1000.0],
            }
        )
        flux = nebulae.frew_halpha(table)[0]
        luminosity = 4 * np.pi * (1000.0 * lines.PC_CM) ** 2 * flux
        display = lines.luminosity_to_display(luminosity)
        assert nebulae.magnitude(table)[0] == pytest.approx(-2.5 * np.log10(display))
        theta2 = (30.0 * nebulae.ARCSEC) * (20.0 * nebulae.ARCSEC)
        assert flux == pytest.approx(1e-3 * np.pi * theta2, rel=1e-6)


def test_a_depth_from_velocity_keeps_its_scale():
    shape = shapes.scaled(_shape("x", depth_scales=False), 4000.0, 1)
    assert np.allclose(shape.centres[0], [2.0, 4.0, 3.0])
    shape = shapes.scaled(_shape("x", depth_scales=True), 4000.0, 1)
    assert np.allclose(shape.centres[0], [2.0, 4.0, 6.0])


class TestLinks:
    """Sky-culture members and WISE regions that find their nebula."""

    @pytest.fixture
    def built(self, tmp_path):
        return write_registry(
            tmp_path / "reg", random_stars(3), galaxies=GALAXIES, nebulae=NEBULAE
        )

    def test_a_simbad_object_that_a_nebula_links_is_that_nebula(self, built):
        places = {
            "M 76": Place(1.0, 2.0, oid=42),
            "LMC nebula": Place(3.0, 4.0, oid=43),
            "Elsewhere": Place(5.0, 6.0, oid=99),
            "Unknown": Place(7.0, 8.0),
        }
        with Registry(built.root).reader() as registry:
            found = deep_sky_ids(registry, places)
        assert found == {"M 76": built.nebulae[0], "LMC nebula": built.nebulae[2]}

    def test_a_nebula_of_mw_has_a_figure_position(self, built):
        ids = [built.nebulae[0], built.nebulae[1], built.nebulae[2]]
        with Registry(built.root).reader() as registry:
            found, places = skycultures.positions(
                registry, ids, np.zeros(0), built.galaxies[0]
            )
        assert set(found) == {built.nebulae[0]}
        assert np.linalg.norm(found[built.nebulae[0]]) == pytest.approx(1000.0)
        # One with no distance and the LMC's, drawn in gx, stand in; the LMC's
        # at its adopted distance, its host's.
        assert places == {
            built.nebulae[1]: {
                "ra": 40.0,
                "dec": 12.0,
                "distance": None,
                "source": None,
            },
            built.nebulae[2]: {
                "ra": 81.0,
                "dec": -69.7,
                "distance": LMC_DISTANCE,
                "source": "adopted",
            },
        }

    def test_a_wise_region_carries_the_id_of_its_nebula(self, built):
        ids, ingest = emission_build.nebula_ids(
            ["G279.4-32.6", "G000.0+00.0"], built.root
        )
        assert ids.tolist() == [built.nebulae[2], 0]
        with Registry(built.root).reader() as registry:
            assert ingest == registry.last_ingest > 0
