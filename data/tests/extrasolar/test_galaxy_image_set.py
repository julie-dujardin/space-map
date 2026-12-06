"""Tests for the level-2 image set's fields and brick list (`image_set`)."""

import gzip
import json

import numpy as np
from astropy.table import Table

from space_map_data.extrasolar.galaxies import image_set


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
        name=np.array([f"G{k}" for k in range(n)]),
        pgc=np.arange(n),
        ra=np.array(ra, float),
        dec=np.array(dec, float),
        r26=np.array(r26, float),
        r26_source=np.array(["sga-2020"] * n),
        sga2020=[None] * n,
    )


def test_fields_take_their_bricks_and_regions(tmp_path):
    bricks = _bricks(tmp_path)
    # G0 spans both rows of the second column; G1 is inside b02; G2's centre
    # is in b03, which no region covers.
    selection = _selection([0.4, 0.6, 0.9], [0.1, 0.0, 0.0], [150.0, 100.0, 50.0])
    entries, counts = image_set.fields(selection, bricks)
    assert counts == {"outside DR11": 1}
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


def test_write_stores_the_fields_and_the_union_of_bricks(tmp_path):
    entries = [
        {"name": "G0", "bricks": [["north", "b11"], ["south", "b01"]]},
        {"name": "G1", "bricks": [["south", "b01"]]},
    ]
    listed = image_set.write(entries, tmp_path / "set", tmp_path / "bricks.txt.gz")
    assert listed == 2
    with gzip.open(tmp_path / "bricks.txt.gz", "rt") as f:
        assert f.read() == "north b11\nsouth b01\n"
    with gzip.open(tmp_path / "set" / image_set.SET_FILE, "rt") as f:
        assert json.load(f) == entries


def test_a_tiny_r26_takes_the_floor_for_its_field(tmp_path):
    # HECATE gives some galaxies an R26 under an arcsec.
    entries, _ = image_set.fields(_selection([0.6], [0.0], [0.19]), _bricks(tmp_path))
    assert entries[0]["r26_arcsec"] == 0.19
    assert entries[0]["field_arcsec"] == round(
        image_set.FIELD_SHARE * image_set.MIN_R26, 2
    )
