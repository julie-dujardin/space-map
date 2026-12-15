"""Tests for the level-2 image set's fields, manifest and brick list (`image_set`)."""

import gzip
import json

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from space_map_data.export.extrasolar import galaxy_tree
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies import cosmology, image_set, images, structure
from space_map_data.extrasolar.registry import Registry
from tests.extrasolar.export_registry import galaxy, random_stars, write_registry


def _bricks(tmp_path) -> image_set.Bricks:
    """Two rows of four 0.25° bricks. The south covers all but the last of
    the lower row; the north the second of the upper row, which the south
    covers too."""
    names, boxes = [], []
    for row, (dec1, dec2) in enumerate(((-0.125, 0.125), (0.125, 0.375))):
        for k in range(4):
            names.append(f"b{row}{k}")
            boxes.append((0.25 * k, 0.25 * (k + 1), dec1, dec2))
    box = np.array(boxes)
    Table(
        {
            "BRICKNAME": names,
            "RA1": box[:, 0],
            "RA2": box[:, 1],
            "DEC1": box[:, 2],
            "DEC2": box[:, 3],
        }
    ).write(tmp_path / "survey-bricks.fits.gz")
    south = [n for n in names if n != "b03"]
    for region, covered in (("south", south), ("north", ["b11"])):
        Table(
            {
                "brickname": covered,
                "nexp_g": [1] * len(covered),
                "nexp_r": [2] * len(covered),
            }
        ).write(tmp_path / f"survey-bricks-dr11-{region}.fits.gz")
    return image_set.Bricks(tmp_path)


def _selection(ra, dec, r26) -> image_set.Selection:
    n = len(ra)
    return image_set.Selection(
        id=np.arange(100, 100 + n),
        name=np.array([f"G{k}" for k in range(n)]),
        pgc=np.arange(n),
        ra=np.array(ra, float),
        dec=np.array(dec, float),
        z=np.full(n, 0.01),
        r26=np.array(r26, float),
        r26_source=np.array(["sga-2020"] * n),
        sga2020=[None] * n,
        shape={c: np.full(n, 7) for c in image_set.SHAPE_COLUMNS},
        geometry_source=np.array([image_set.SHAPE_ROW] * n),
        edge_on=np.zeros(n, bool),
    )


def test_fields_take_their_bricks_and_regions(tmp_path):
    bricks = _bricks(tmp_path)
    # G0 spans both rows of the second column; G1 is inside b02; G2's centre
    # is in b03, which no region covers.
    selection = _selection([0.4, 0.6, 0.9], [0.1, 0.0, 0.0], [150.0, 100.0, 50.0])
    entries, counts = image_set.fields(selection, bricks)
    assert counts == {"outside DR11": 1, "field over MAX_FIELD_ARCSEC": 0}
    by_name = {e["name"]: e for e in entries}
    assert set(by_name) == {"G0", "G1"}
    assert by_name["G0"]["region"] == "mixed"
    assert sorted(map(tuple, by_name["G0"]["bricks"])) == [
        ("north", "b11"),
        ("south", "b01"),
    ]
    assert by_name["G0"]["field_arcsec"] == round(image_set.FIELD_SHARE * 150, 2)
    assert (by_name["G1"]["region"], by_name["G1"]["bricks"]) == (
        "south",
        [["south", "b02"]],
    )
    assert by_name["G1"]["missing"] == []


def test_a_field_past_the_largest_is_left_out(tmp_path):
    r26 = image_set.MAX_FIELD_ARCSEC / image_set.FIELD_SHARE
    entries, counts = image_set.fields(
        _selection([0.6, 0.6], [0.0, 0.0], [r26, r26 + 1]), _bricks(tmp_path)
    )
    assert [e["name"] for e in entries] == ["G0"]
    assert counts["field over MAX_FIELD_ARCSEC"] == 1


def test_a_field_reaching_an_uncovered_brick_names_it(tmp_path):
    bricks = _bricks(tmp_path)
    entries, _ = image_set.fields(_selection([0.7], [0.0], [100.0]), bricks)
    assert entries[0]["missing"] == ["b03"]
    assert entries[0]["bricks"] == [["south", "b02"]]


def test_a_field_across_ra_zero(tmp_path):
    bricks = _bricks(tmp_path)
    # 0.01° from RA 0: the field reaches past 360°, where no brick is.
    entries, _ = image_set.fields(_selection([0.01], [0.0], [100.0]), bricks)
    assert entries[0]["bricks"] == [["south", "b00"]]


def test_fields_carry_what_the_bake_takes_from_the_row(tmp_path):
    entries, _ = image_set.fields(_selection([0.6], [0.0], [100.0]), _bricks(tmp_path))
    entry = entries[0]
    assert (entry["id"], entry["z"], entry["edge_on"]) == (100, 0.01, False)
    assert entry["shape"] == dict.fromkeys(image_set.SHAPE_COLUMNS, 7)
    assert entry["geometry_source"] == image_set.SHAPE_ROW


def test_write_stores_the_manifest_and_the_union_of_bricks(tmp_path):
    entries = [
        {"name": "G0", "bricks": [["north", "b11"], ["south", "b01"]]},
        {"name": "G1", "bricks": [["south", "b01"]]},
    ]
    listed = image_set.write(entries, tmp_path, "t1")
    assert listed == 2
    with gzip.open(tmp_path / image_set.BRICK_LIST.name, "rt") as f:
        assert f.read() == "north b11\nsouth b01\n"
    with gzip.open(tmp_path / image_set.MANIFEST_FILE, "rt") as f:
        manifest = json.load(f)
    assert manifest == [e | image_set.SURVEY | {"token": "t1"} for e in entries]
    assert manifest[0]["zero_points"] == {"g": 22.5, "r": 22.5}


def test_a_tiny_r26_takes_the_floor_for_its_field(tmp_path):
    # HECATE gives some galaxies an R26 under an arcsec.
    entries, _ = image_set.fields(_selection([0.6], [0.0], [0.19]), _bricks(tmp_path))
    assert entries[0]["r26_arcsec"] == 0.19
    assert entries[0]["field_arcsec"] == round(
        image_set.FIELD_SHARE * image_set.MIN_R26, 2
    )


# The rows of the set's rule: by D25 (G0), by distance (G2, G4); and out:
# a DESI half-light diameter of D25 0.74′ (G1), an LVG Holmberg diameter of
# D25 0.83′ (G5), and the galaxy of the Sun (G3).
ROWS = [
    galaxy(
        30.0,
        10.0,
        100e6,
        name="G0",
        shape={
            "diameter": 2.0,
            "shape_source": "hecate",
            "axis_ratio": 0.5,
            "position_angle": 40.0,
        },
    )
    | {"_xids": [("hecate", "pgc", "1001"), ("pgc", "leda", "5")]},
    galaxy(
        31.0,
        10.0,
        300e6,
        name="G1",
        shape={"diameter": 0.4, "shape_source": "desi-dr1"},
    ),
    galaxy(32.0, 10.0, 20e6, name="G2", shape={"diameter": None, "shape_source": None})
    | {"_xids": [("pgc", "leda", "7"), ("pgc", "leda", "3")]},
    galaxy(
        266.4,
        -29.0,
        8277.0,
        name="Milky Way",
        shape={"diameter": 60.0, "shape_source": "hecate"},
    ),
    galaxy(
        33.0, 10.0, 10e6, name="G4", shape={"diameter": 0.9, "shape_source": "hecate"}
    ),
    galaxy(
        34.0, 10.0, 100e6, name="G5", shape={"diameter": 1.2, "shape_source": "lvg"}
    ),
]


class TestFromRows:
    """The set from the registry's Redshift rows (`image_set.from_rows`)."""

    @pytest.fixture
    def built(self, tmp_path):
        built = write_registry(tmp_path / "reg", random_stars(3), galaxies=ROWS)
        sga = tmp_path / "SGA-2020.fits"
        fits.HDUList(
            [
                fits.PrimaryHDU(),
                fits.BinTableHDU(
                    Table(
                        {
                            "GALAXY": ["NGC0001", "NGC0002"],
                            "PGC": [1001, 9],
                            "RA": [30.0005, 30.0],
                            "DEC": [10.0, 10.0],
                            "D26": [3.0, 0.2],
                        }
                    ),
                    name="ELLIPSE",
                ),
            ]
        ).writeto(sga)
        salo = tmp_path / "galaxies.tsv"
        salo.write_text(
            "#VizieR\n_RA\t_DE\tRmax\tFlag\n"
            "deg\tdeg\tarcsec\t\n"
            "---\t---\t---\t---\n"
            "32.001\t10.0\t20\tz\n"
            "33.0\t10.0\t20\tok\n"
            "34.01\t10.0\t20\tz\n"
        )
        return built, sga, salo

    def _set(self, built, maps=None) -> tuple[image_set.Selection, dict]:
        rows, sga, salo = built
        with Registry(rows.root).reader() as registry:
            selection = image_set.from_rows(registry, sga, salo, rows.galaxies[3], maps)
        names = {i: row["_name"] for i, row in zip(rows.galaxies, ROWS)}
        return selection, {names[int(i)]: k for k, i in enumerate(selection.id)}

    def test_the_rule_picks_by_d25_and_by_distance(self, built):
        _, at = self._set(built)
        assert sorted(at) == ["G0", "G2", "G4"]

    def test_each_galaxy_takes_its_pgc_number_and_name(self, built):
        selection, at = self._set(built)
        assert selection.pgc[at["G0"]] == 1001
        assert selection.pgc[at["G2"]] == 3
        assert selection.pgc[at["G4"]] == 0
        rows = built[0]
        assert selection.name[at["G0"]] == "PGC1001"
        assert selection.name[at["G4"]] == f"ID{rows.galaxies[4]}"

    def test_r26_from_sga_2020_else_the_d25_at_the_set_ratio(self, built):
        selection, at = self._set(built)
        # SGA-2020 has NGC0002 nearer G0, and NGC0001 of its PGC number.
        assert selection.sga2020[at["G0"]] == "NGC0001"
        assert selection.r26[at["G0"]] == 90.0
        assert selection.r26_source[at["G0"]] == "sga-2020"
        # D26 / D25 is 3 / 2 over the one galaxy with both.
        assert selection.r26[at["G4"]] == pytest.approx(0.9 * 1.5 * 30)
        assert selection.r26_source[at["G4"]] == "hecate"
        assert selection.r26[at["G2"]] == image_set.NO_SIZE_R26
        assert selection.r26_source[at["G2"]] == "none"

    def test_the_row_gives_its_redshift_shape_and_edge_on_flag(self, built):
        selection, at = self._set(built)
        rows = built[0]
        assert selection.z[at["G2"]] == pytest.approx(
            cosmology.redshift_of_comoving(20.0)
        )
        with Registry(rows.root).reader() as registry:
            region = int(
                sky.region_of(sky.cells(np.array([30.0]), np.array([10.0])))[0]
            )
            exported, _ = galaxy_tree.galaxy_rows(galaxy_tree.read(registry, region))
        k = int(np.flatnonzero(exported["id"] == rows.galaxies[0])[0])
        for c in image_set.SHAPE_COLUMNS:
            assert selection.shape[c][at["G0"]] == exported[c][k]
        # Salo's flagged galaxy at G5 matches no galaxy of the set.
        assert list(selection.edge_on[[at["G0"], at["G2"], at["G4"]]]) == [
            False,
            True,
            False,
        ]
        assert set(selection.geometry_source) == {image_set.SHAPE_ROW}

    def test_a_guessed_row_with_a_map_takes_its_geometry(self, built):
        rows = built[0]
        ids = np.sort(np.array([rows.galaxies[0], rows.galaxies[4]], np.int64))
        maps = {
            "id": ids,
            "rest_gr": np.full(2, 0.5),
            "position_angle": np.full(2, 20.0),
            "axis_ratio": np.full(2, 0.4),
            "inclination": np.full(2, 70.0),
        }
        selection, at = self._set(built, maps)
        # G0's catalogue geometry outranks its map; G4 has none of its own.
        assert selection.geometry_source[at["G0"]] == image_set.SHAPE_ROW
        assert selection.geometry_source[at["G4"]] == images.MEASURED
        assert not selection.shape["flags"][at["G4"]] & structure.TILT_GUESSED
