"""Tests for the level-2 image set's fields, manifest and brick list (`image_set`)."""

import gzip
import json
from dataclasses import replace

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from space_map_data.export.extrasolar import galaxy_tree
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies import (
    cosmology,
    image_set,
    images,
    sdss,
    structure,
)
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


def _selection(ra, dec, r26, ratio=None, angle=None) -> image_set.Selection:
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
        axis_ratio=np.array(ratio if ratio else [np.nan] * n, float),
        position_angle=np.array(angle if angle else [np.nan] * n, float),
        first=np.ones(n, bool),
        sga_mosaic=[None] * n,
    )


def test_fields_take_their_bricks_and_regions(tmp_path):
    bricks = _bricks(tmp_path)
    # G0 spans both rows of the second column; G1 is inside b02; G2's centre
    # is in b03, which no region covers.
    selection = _selection([0.4, 0.6, 0.9], [0.1, 0.0, 0.0], [150.0, 100.0, 50.0])
    entries, counts = image_set.fields(selection, bricks)
    assert counts == {
        "outside DR11": 1,
        "field over MAX_FIELD_ARCSEC": 0,
        "fixed image": 0,
        "group mosaic": 0,
    }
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


def test_a_galaxy_on_a_group_mosaic_names_its_files_and_no_bricks(tmp_path):
    folder = "sga-2020-products/000/NGC0001_GROUP"
    selection = replace(
        _selection([0.6], [0.0], [100.0]), first=np.zeros(1, bool), sga_mosaic=[folder]
    )
    entries, counts = image_set.fields(selection, _bricks(tmp_path))
    stem = f"{folder}/NGC0001_GROUP-largegalaxy-"
    entry = entries[0]
    assert entry["survey"] == "sga-2020"
    assert entry["images"] == {
        "g": f"{stem}image-g.fits.fz",
        "r": f"{stem}image-r.fits.fz",
    }
    assert entry["maskbits"] == f"{stem}maskbits.fits.fz"
    assert entry["tractor"] == f"{stem}tractor.fits"
    # The field is the DR11 fallback's; the region is the centre's.
    assert entry["field_arcsec"] == round(image_set.FIELD_SHARE * 100, 2)
    assert entry["region"] == "south"
    assert "bricks" not in entry
    assert counts["group mosaic"] == 1
    assert image_set.write(entries, tmp_path / "out", "t") == 0
    with gzip.open(tmp_path / "out" / image_set.MANIFEST_FILE) as f:
        assert json.load(f)[0]["credit_url"] == image_set.SGA_SURVEY["credit_url"]


def test_large_early_types_and_their_groups_take_dr11():
    taken = image_set.dr11_halos(
        sersic=np.array([4.0, 1.0, 4.0, 4.0, 2.9, 4.0]),
        g_r=np.array([0.8, 0.5, 0.8, 0.7, 0.9, np.nan]),
        r26_arcsec=np.array([60.0, 60.0, 40.0, 60.0, 60.0, 60.0]),
        group=np.array(["A", "A", "B", "C", "D", "E"]),
    )
    # A's early type takes its late-type neighbour too; B is small, C blue,
    # D not concentrated, E without SB26 photometry.
    assert list(taken) == [True, True, False, False, False, False]


def test_a_row_with_no_centre_has_no_sga_2020_entry(tmp_path):
    sga = tmp_path / "SGA-2020.fits"
    columns = {
        "GALAXY": ["NGC0001"],
        "PGC": [1],
        "RA": [30.0],
        "DEC": [10.0],
        "D26": [1.0],
        "GROUP_NAME": ["NGC0001"],
        "GROUP_PRIMARY": [True],
        "GROUP_RA": [30.0],
        "G_MAG_SB26": [15.0],
        "R_MAG_SB26": [14.5],
    }
    _write_sga(sga, columns, [1.0])
    atlas = image_set._Atlas.read(sga)
    near = atlas.near(np.array([30.0, np.nan, 40.0]), np.array([10.0, 10.0, 10.0]))
    assert list(near) == [True, False, False]


def test_a_group_with_no_primary_row_takes_dr11(tmp_path):
    sga = tmp_path / "SGA-2020.fits"
    columns = {
        "GALAXY": ["NGC0001", "ESO436-018"],
        "PGC": [1, 2],
        "RA": [30.0, 40.0],
        "DEC": [10.0, 10.0],
        "D26": [1.0, 1.0],
        "GROUP_NAME": ["NGC0001", "ESO436-018_GROUP"],
        "GROUP_PRIMARY": [True, False],
        "GROUP_RA": [30.0, 40.0],
        "G_MAG_SB26": [15.0, 15.0],
        "R_MAG_SB26": [14.5, 14.5],
    }
    _write_sga(sga, columns, [1.0, 1.0])
    assert list(image_set._Atlas.read(sga).dr11) == [False, True]


def _write_sga(path, ellipse: dict, sersic: list[float]) -> None:
    fits.HDUList(
        [
            fits.PrimaryHDU(),
            fits.BinTableHDU(Table(ellipse), name="ELLIPSE"),
            fits.BinTableHDU(Table({"SERSIC": sersic}), name="TRACTOR"),
        ]
    ).writeto(path)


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


# A fixed image's entry, as `image_set.fixed_images` gives it.
IMAGE = {"survey": "s", "archive": "s/a.tar.gz", "credit": "C", "gaia_sources": ["g"]}
FRAMES = {"survey": "f", "frames": "f", "bin": 5, "gaia_sources": ["g"]}


class TestFixedImages:
    """A galaxy with a fixed image takes its entry in place of a DR11 field."""

    def test_the_entry_replaces_the_field_outside_dr11_too(self, tmp_path):
        # G2's centre is in b03, which no region covers.
        selection = _selection([0.6, 0.62, 0.9], [0.0, 0.0, 0.0], [100.0] * 3)
        entries, counts = image_set.fields(selection, _bricks(tmp_path), {2: IMAGE})
        assert counts == {
            "outside DR11": 0,
            "field over MAX_FIELD_ARCSEC": 0,
            "fixed image": 1,
            "group mosaic": 0,
        }
        fixed = entries[2]
        assert fixed["name"] == "G2"
        assert {k: fixed[k] for k in IMAGE} == IMAGE
        assert "bricks" not in fixed and "field_arcsec" not in fixed
        assert "body" not in fixed
        assert fixed["shape"] == dict.fromkeys(image_set.SHAPE_COLUMNS, 7)
        assert "neighbours" not in entries[0]

    def test_its_neighbours_are_the_set_within_reach(self, tmp_path, monkeypatch):
        # From G0: G1 0.02° off, G2 0.03° (no size), G3 0.5°.
        selection = _selection(
            [0.6, 0.62, 0.63, 1.1],
            [0.0] * 4,
            [300.0, 45.0, 30.0, 60.0],
            ratio=[0.5, 0.4, 0.3, np.nan],
            angle=[10.0, 33.33, 20.0, 50.0],
        )
        selection = replace(
            selection, r26_source=np.array(["sga-2020", "hecate", "none", "hecate"])
        )
        bricks = _bricks(tmp_path)
        monkeypatch.setattr(image_set, "NEIGHBOUR_REACH_ARCSEC", 1000.0)
        entries, _ = image_set.fields(selection, bricks, {0: IMAGE})
        assert entries[0]["neighbours"] == [[0.62, 0.0, 1.5, 0.4, 33.3]]
        monkeypatch.setattr(image_set, "NEIGHBOUR_REACH_ARCSEC", 2000.0)
        entries, _ = image_set.fields(selection, bricks, {0: IMAGE})
        # No axis ratio: a circle.
        assert entries[0]["neighbours"][1] == [1.1, 0.0, 2.0, 1.0, 0.0]

    def test_the_sky_fit_of_frames_skips_the_rows_ellipse(self, tmp_path):
        selection = _selection(
            [0.6, 0.9], [0.0, 0.0], [100.0, 50.0], ratio=[0.62, np.nan], angle=[22.7, 0]
        )
        entries, _ = image_set.fields(
            selection, _bricks(tmp_path), {0: FRAMES, 1: FRAMES}
        )
        assert entries[0]["body"] == [round(sdss.BODY_R26 * 100.0, 1), 0.62, 22.7]
        assert entries[1]["body"] == [round(sdss.BODY_R26 * 50.0, 1), 1.0, 0.0]

    def test_write_keeps_its_own_survey_and_lists_no_bricks(self, tmp_path):
        entries = [
            {"name": "G0", "bricks": [["south", "b01"]]},
            {"name": "G1"} | IMAGE,
        ]
        assert image_set.write(entries, tmp_path, "t1") == 1
        with gzip.open(tmp_path / image_set.MANIFEST_FILE, "rt") as f:
            manifest = json.load(f)
        assert manifest[0]["survey"] == image_set.SURVEY["survey"]
        assert manifest[1] == {"name": "G1"} | IMAGE | {"token": "t1"}

    def test_the_repo_names_its_files_under_the_structure_downloads(self):
        fixed = image_set.fixed_images()
        m31 = fixed[2557]
        assert m31["survey"] == "tempel-2011-m31"
        assert m31["archive"] == "tempel-2011-m31/m31_sdss.tar.gz"
        assert m31["images"]["r"] == "m31_sdss_obs_flux_nomask_r.fit"
        assert m31["ps1_sources"] is None
        assert m31["distribution"] == "non-commercial"
        assert len(m31["gaia_sources"]) == 4
        m33 = fixed[5818]
        assert (m33["survey"], m33["frames"], m33["bin"]) == (
            "sdss-dr17-m33",
            "sdss-dr17-m33",
            5,
        )
        assert m33["gaia_sources"] == ["gaia-dr3-m33/gaia-dr3-m33.csv"]
        assert m33["zero_points"] == {"g": 22.5, "r": 22.5}
        assert (
            m33["credit_url"] == "https://www.sdss.org/collaboration/image-use-policy/"
        )

    @pytest.mark.parametrize(
        ("given", "error"),
        [
            ("pixels: sdss-dr17-m33, bin: 1, images: {g: g.fits}", "`bin` or"),
            ("pixels: sdss-dr17-m33, images: {g: g.fits}", "not one archive"),
        ],
    )
    def test_an_image_names_one_kind_of_pixels(self, tmp_path, given, error):
        path = tmp_path / "fixed.yaml"
        path.write_text(
            f"- {{pgc: 1, {given}, stars: [], zero_point: 22.5,"
            " source: S, credit: C, license: L}\n"
        )
        with pytest.raises(ValueError, match=error):
            image_set.fixed_images(path)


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
                            "GALAXY": ["NGC0001", "NGC0002", "NGC0003", "NGC0004"],
                            "PGC": [1001, 9, 0, 0],
                            "RA": [30.0005, 30.0, 31.0, 34.0],
                            "DEC": [10.0, 10.0, 10.0, 10.0],
                            "D26": [3.0, 0.2, 0.5, 2.0],
                            "GROUP_NAME": [
                                "NGC0001_GROUP",
                                "NGC0001_GROUP",
                                "NGC0003",
                                "NGC0004",
                            ],
                            "GROUP_PRIMARY": [True, False, True, True],
                            "GROUP_RA": [30.0002, 30.0002, 31.0, 34.0],
                            "G_MAG_SB26": [15.0, 17.0, 16.0, 14.0],
                            "R_MAG_SB26": [14.2, 16.5, 15.6, 13.1],
                        }
                    ),
                    name="ELLIPSE",
                ),
                fits.BinTableHDU(
                    Table({"SERSIC": [4.0, 1.0, 1.0, 4.0]}), name="TRACTOR"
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

    def _set(self, built, maps=None, whole=False) -> tuple[image_set.Selection, dict]:
        rows, sga, salo = built
        with Registry(rows.root).reader() as registry:
            selection = image_set.from_rows(
                registry, sga, salo, rows.galaxies[3], maps, whole
            )
        names = {i: row["_name"] for i, row in zip(rows.galaxies, ROWS)}
        return selection, {names[int(i)]: k for k, i in enumerate(selection.id)}

    def test_the_rule_picks_by_d25_and_by_distance(self, built):
        _, at = self._set(built)
        assert sorted(at) == ["G0", "G2", "G4"]

    def test_the_whole_atlas_adds_the_galaxies_at_an_sga_2020_entry(self, built):
        selection, at = self._set(built, whole=True)
        assert sorted(at) == ["G0", "G1", "G2", "G4", "G5"]
        assert [bool(selection.first[at[n]]) for n in ("G0", "G1", "G5")] == [
            True,
            False,
            False,
        ]
        # G1's entry takes its group mosaic; G5's is a large early type, and
        # the first set keeps DR11's bricks.
        assert selection.sga_mosaic[at["G1"]] == "sga-2020-products/031/NGC0003"
        assert selection.sga_mosaic[at["G5"]] is None
        assert selection.sga_mosaic[at["G0"]] is None
        assert selection.sga2020[at["G5"]] == "NGC0004"
        # D26 / D25 stays the first set's.
        assert selection.r26[at["G4"]] == pytest.approx(0.9 * 1.5 * 30)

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

    def test_the_row_gives_its_axis_ratio_and_position_angle(self, built):
        selection, at = self._set(built)
        assert selection.axis_ratio[at["G0"]] == pytest.approx(0.5)
        assert selection.position_angle[at["G0"]] == pytest.approx(40.0)
        assert np.isnan(selection.axis_ratio[at["G2"]])

    def test_a_guessed_row_with_a_map_takes_its_geometry(self, built):
        rows = built[0]
        ids = np.sort(np.array([rows.galaxies[0], rows.galaxies[4]], np.int64))
        maps = {
            "id": ids,
            "rest_gr": np.full(2, 0.5),
            "position_angle": np.full(2, 20.0),
            "axis_ratio": np.full(2, 0.4),
            "inclination": np.full(2, 70.0),
            "dust_view": np.full(2, np.nan),
        }
        selection, at = self._set(built, maps)
        # G0's catalogue geometry outranks its map; G4 has none of its own.
        assert selection.geometry_source[at["G0"]] == image_set.SHAPE_ROW
        assert selection.geometry_source[at["G4"]] == images.MEASURED
        assert not selection.shape["flags"][at["G4"]] & structure.TILT_GUESSED
