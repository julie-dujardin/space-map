"""Tests for the value distributions of the extrasolar kind pages."""

from types import SimpleNamespace

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.categories import (
    GALAXIES_SLUG,
    NEBULAE_SLUG,
    PLANETS_SLUG,
    STAR_SYSTEMS_SLUG,
)
from space_map_data.export.extrasolar import build
from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.groups import distributions as d
from space_map_data.export.groups import star_family
from space_map_data.export.groups.kind_pages import scan_metadata
from space_map_data.extrasolar.tables import METADATA, WHITE_DWARF_FIT
from tests.extrasolar.export_registry import galaxy, nebula, write_registry
from tests.extrasolar.test_export_systems import (
    DORMANT,
    SYSTEMS,
    XRAY_AT,
    XRAY_ROOT,
    XRAY_ROW,
    _stars,
)

WHITE_DWARF_PAGE = star_family.PAGES.slug("white-dwarf")
BLACK_HOLE_PAGE = star_family.PAGES.slug("black-hole")
STELLAR_PAGE = star_family.PAGES.slug("stellar-black-hole")
SUPERMASSIVE_PAGE = star_family.PAGES.slug("supermassive-black-hole")
XRB_PAGE = star_family.PAGES.slug("x-ray-binary")
COMPACT_PAGE = star_family.PAGES.slug("compact-object")
TREE = star_family.PAGES


def _batches(rows: pa.Table, pages: dict[str, list[bool]]):
    return iter([(rows, {page: np.array(on) for page, on in pages.items()})])


class TestMeasure:
    """Bins sit on one grid, so the pages of a tree share their edges."""

    def test_log_bins(self):
        measure = d.Measure("m", "solar_mass", per_decade=4)
        assert measure.bins(np.array([1.0, 1.7, 1.8, 10.0, 0.5])).tolist() == [
            0,
            0,
            1,
            4,
            -2,
        ]
        assert [measure.edge(k) for k in (-2, 0, 1, 4)] == [0.3162, 1.0, 1.778, 10.0]

    def test_linear_bins(self):
        measure = d.Measure("m", "solar_mass", width=0.05)
        assert measure.bins(np.array([0.6, 0.62, 0.649])).tolist() == [12, 12, 12]
        assert [measure.edge(k) for k in (12, 13)] == [0.6, 0.65]


class TestChartPages:
    """A chart goes on its page and the pages below it, in its own tree."""

    def test_the_tree_below(self):
        chart = d.CHARTS[0]
        assert chart.under == WHITE_DWARF_PAGE
        assert chart.on(WHITE_DWARF_PAGE)
        assert chart.on(star_family.PAGES.slug("zz-ceti-variable"))
        assert not chart.on(COMPACT_PAGE)
        assert not chart.on(BLACK_HOLE_PAGE)
        assert not chart.on("cat-stars")

    def test_a_root_page(self):
        (chart,) = [c for c in d.CHARTS if c.measure.key == "galaxy_light_travel_time"]
        assert chart.on(GALAXIES_SLUG)
        assert chart.on("galaxy-satellite")
        assert chart.on("galaxy-bl-lac")

    def test_a_single_page(self):
        (chart,) = [c for c in d.CHARTS if c.measure.key == "star_system_size"]
        assert chart.on(STAR_SYSTEMS_SLUG)
        assert not chart.on("cat-planetary-systems")
        assert not chart.on(BLACK_HOLE_PAGE)


SOURCE = d.Source("test", None, lambda reader, members: iter(()))
OTHER_SOURCE = d.Source("other", None, lambda reader, members: iter(()))
MASS = d.Measure("mass", "solar_mass", per_decade=1)
KIND = d.Measure("kind")
SIZE = d.Measure("size", labels=("2", "3", "4"))


def _value(name):
    return lambda rows: rows[name].to_numpy(zero_copy_only=False)


class TestTally:
    """Counts of the values of each page."""

    @pytest.fixture(autouse=True)
    def few(self, monkeypatch):
        monkeypatch.setattr(d, "MIN_VALUES", 3)

    def test_numeric_bins_from_the_smallest_to_the_largest_value(self):
        chart = d.Chart(MASS, SOURCE, _value("mass"), BLACK_HOLE_PAGE, TREE)
        rows = pa.table({"mass": [5.0, 7.0, 2e6, np.nan, 0.0]})
        out = d.tally({SOURCE: _batches(rows, {BLACK_HOLE_PAGE: [True] * 5})}, (chart,))
        assert out == {
            BLACK_HOLE_PAGE: [
                {
                    "key": "mass",
                    "unit": "solar_mass",
                    "scale": "log",
                    "edges": [1.0, 10.0, 100.0, 1e3, 1e4, 1e5, 1e6, 1e7],
                    "counts": [2, 0, 0, 0, 0, 0, 1],
                }
            ]
        }

    def test_two_sources_fill_one_chart(self):
        charts = (
            d.Chart(MASS, SOURCE, _value("mass"), BLACK_HOLE_PAGE, TREE),
            d.Chart(MASS, OTHER_SOURCE, _value("mass"), BLACK_HOLE_PAGE, TREE),
        )
        stellar = pa.table({"mass": [5.0, 8.0]})
        central = pa.table({"mass": [4e6, 6e9]})
        out = d.tally(
            {
                SOURCE: _batches(stellar, {BLACK_HOLE_PAGE: [True, True]}),
                OTHER_SOURCE: _batches(central, {BLACK_HOLE_PAGE: [True, True]}),
            },
            charts,
        )
        (chart,) = out[BLACK_HOLE_PAGE]
        assert chart["edges"][0] == 1.0 and chart["edges"][-1] == 1e10
        assert chart["counts"] == [2, 0, 0, 0, 0, 0, 1, 0, 0, 1]

    def test_pages_out_of_the_tree_and_short_pages_get_none(self):
        chart = d.Chart(MASS, SOURCE, _value("mass"), BLACK_HOLE_PAGE, TREE)
        rows = pa.table({"mass": [5.0, 6.0, 7.0]})
        out = d.tally(
            {
                SOURCE: _batches(
                    rows,
                    {
                        BLACK_HOLE_PAGE: [True, True, True],
                        STELLAR_PAGE: [True, True, False],
                        COMPACT_PAGE: [True, True, True],
                    },
                )
            },
            (chart,),
        )
        assert list(out) == [BLACK_HOLE_PAGE]

    def test_categorical_bars_most_first_and_other_last(self):
        chart = d.Chart(KIND, SOURCE, _value("kind"), XRB_PAGE, TREE)
        rows = pa.table({"kind": ["a", "b", "b", None, "b", "a", "c"] + ["other"] * 4})
        out = d.tally({SOURCE: _batches(rows, {XRB_PAGE: [True] * 11})}, (chart,))
        assert out[XRB_PAGE] == [
            {"key": "kind", "labels": ["b", "a", "c", "other"], "counts": [3, 2, 1, 4]}
        ]

    def test_categorical_bars_in_the_order_of_the_labels(self):
        chart = d.Chart(SIZE, SOURCE, _value("size"), XRB_PAGE, TREE)
        rows = pa.table({"size": ["4", "2", "2", "4"]})
        out = d.tally({SOURCE: _batches(rows, {XRB_PAGE: [True] * 4})}, (chart,))
        assert out[XRB_PAGE] == [
            {"key": "size", "labels": ["2", "4"], "counts": [2, 2]}
        ]

    def test_one_label_says_nothing(self):
        chart = d.Chart(KIND, SOURCE, _value("kind"), XRB_PAGE, TREE)
        rows = pa.table({"kind": ["a"] * 5})
        assert d.tally({SOURCE: _batches(rows, {XRB_PAGE: [True] * 5})}, (chart,)) == {}

    def test_charts_in_the_order_of_the_table(self):
        charts = (
            d.Chart(KIND, SOURCE, _value("kind"), XRB_PAGE, TREE),
            d.Chart(MASS, SOURCE, _value("mass"), XRB_PAGE, TREE),
        )
        rows = pa.table({"kind": ["a", "b", "b"], "mass": [1.0, 2.0, 3.0]})
        out = d.tally({SOURCE: _batches(rows, {XRB_PAGE: [True] * 3})}, charts)
        assert [chart["key"] for chart in out[XRB_PAGE]] == ["kind", "mass"]


class TestValues:
    def test_white_dwarf_mass_by_the_atmosphere_of_the_class(self):
        rows = pa.table(
            {
                "spectral_class": ["DA", "DB", "hotDQ", None, "DX"],
                "mass_h": [0.6, 0.7, 0.8, 0.9, 1.0],
                "mass_he": [0.5, 0.55, 0.65, 0.75, 0.85],
            }
        )
        assert d.white_dwarf_mass(rows).tolist() == pytest.approx(
            [0.6, 0.55, 0.65, 0.9, 1.0]
        )

    def test_white_dwarf_class(self):
        classes = pa.array(["DAB", "DZ", "DX", "PG1159", None])
        assert d.white_dwarf_class(classes).tolist() == [
            "DA",
            "DZ",
            "other",
            "other",
            None,
        ]

    def test_held_mass_unless_a_rule_fills_it(self):
        star = pa.struct([("mass", pa.float32()), ("assumed", pa.list_(pa.string()))])
        rows = pa.table(
            {
                "star": pa.array(
                    [
                        [{"mass": 9.6, "assumed": []}],
                        [{"mass": 6.0, "assumed": ["mass"]}],
                        None,
                        [{"mass": None, "assumed": None}],
                    ],
                    pa.list_(star),
                )
            }
        )
        found = d.held_mass(rows)
        assert found[0] == pytest.approx(9.6) and np.isnan(found[1:]).all()

    def test_an_x_ray_binary_with_a_star_for_its_compact_object_is_in_no_bar(self):
        (chart,) = [
            c for c in d.CHARTS if c.measure.key == "x_ray_binary_compact_object"
        ]
        rows = pa.table({"compact_type": ["black hole", "compact object", "star"]})
        assert chart.value(rows).tolist() == ["black-hole", "unknown", None]

    def test_central_black_hole_mass_falls_back_on_the_paper(self):
        rows = pa.table({"mass": [4e6, None], "paper_mass": [3e6, 2e9]})
        assert d.central_black_hole_mass(rows).tolist() == [4e6, 2e9]

    def test_ulx_peak_luminosity_is_the_largest_in_watts(self):
        rows = pa.table(
            {
                "peak_luminosity_csc2": [1e39, None],
                "peak_luminosity_4xmm": [3e39, None],
                "peak_luminosity_2sxps": [None, None],
            },
            schema=pa.schema(
                [
                    (f"peak_luminosity_{c}", pa.float64())
                    for c in ("csc2", "4xmm", "2sxps")
                ]
            ),
        )
        found = d.ulx_peak_luminosity(rows)
        assert found[0] == pytest.approx(3e32) and np.isnan(found[1])

    def test_nebula_size_in_light_years(self):
        # 206 265 arcsec at 1 pc is 2 rad: 2 pc across.
        rows = pa.table(
            {
                "major_axis": pa.array([206264.806, None], pa.float32()),
                "minor_axis": pa.array([None, None], pa.float32()),
                "radius": pa.array([None, None], pa.float32()),
                "area": pa.array([None, None], pa.float32()),
                "adopted_distance": [1.0, 10.0],
            }
        )
        found = d.nebula_size(rows)
        assert found[0] == pytest.approx(3.2616, rel=1e-4) and np.isnan(found[1])

    def test_star_system_size(self):
        rows = pa.table({"stars": pa.array([2, 3, 5, 9], pa.int32())})
        assert d.star_system_size(rows).tolist() == ["2", "3", "5+", "5+"]

    def test_discovery_methods_of_two_spellings_count_as_one(self):
        rows = pa.table(
            {"discovery_method": ["Disk Kinematics", "disk kinematics", None]}
        )
        assert d.discovery_method(rows).tolist() == [
            "disk kinematics",
            "disk kinematics",
            None,
        ]


def _tile(ids: list[int], columns: dict) -> SimpleNamespace:
    return SimpleNamespace(numpy=lambda name: np.array(ids), column=columns.__getitem__)


def _members(tiles: list[SimpleNamespace]) -> d.Members:
    reader = SimpleNamespace(
        metadata={
            "compact_families": [{"slug": "compact-object"}, {"slug": "white-dwarf"}],
            "galaxy_families": [{"slug": "spiral", "page": True}],
        },
        root=None,
    )
    members = d.Members(reader)  # ty: ignore[invalid-argument-type]  # a stand-in reader
    for tile in tiles:
        ids = np.array(tile.numpy("id"), np.int64)
        members.add(ids, tile)  # ty: ignore[invalid-argument-type]  # a stand-in tile
    members.finish()
    return members


def _masks(compact, compact_estimated, galaxy=None, galaxy_estimated=None) -> dict:
    zeros = [0] * len(compact)
    return {
        "compact_families": pa.array(compact, pa.uint64()),
        "compact_families_estimated": pa.array(compact_estimated, pa.uint64()),
        "galaxy_families": pa.array(galaxy or zeros, pa.uint64()),
        "galaxy_families_estimated": pa.array(galaxy_estimated or zeros, pa.uint64()),
    }


class TestMembers:
    """A page's members are the Metadata rows with its bit in the published
    or the estimated mask, as its count counts them."""

    def test_the_pages_of_the_bits(self):
        members = _members(
            [
                _tile([9, 3], _masks([0, 0b011], [0b100, 0])),
                _tile([5], _masks([1], [0])),
            ]
        )
        assert members.ids.tolist() == [3, 5, 9]
        pages = members.pages(np.array([5, 4, 3, 9]), d.COMPACT_MASK)
        assert {page: on.tolist() for page, on in pages.items()} == {
            COMPACT_PAGE: [True, False, True, False],
            WHITE_DWARF_PAGE: [False, False, True, False],
        }

    def test_the_scan_keeps_the_published_and_the_estimated_members(self):
        members = _members(
            [_tile([7, 2, 4], _masks([1, 0, None], [0, 0, 2], [0, 0, 0], [0, 0, 1]))]
        )
        assert members.ids.tolist() == [4, 7]
        compact = members.pages(np.array([7, 4]), d.COMPACT_MASK)
        assert {page: on.tolist() for page, on in compact.items()} == {
            COMPACT_PAGE: [True, False],
            WHITE_DWARF_PAGE: [False, True],
        }
        galaxies = members.pages(np.array([7, 4]), d.GALAXY_MASK)
        assert {page: on.tolist() for page, on in galaxies.items()} == {
            "galaxy-spiral": [False, True]
        }

    def test_the_published_masks_alone(self):
        members = _members([_tile([7, 4], _masks([1, 0], [2, 2]))])
        ids = np.array([4, 7, 8])
        assert members.masks(ids, d.COMPACT_MASK, False).tolist() == [0, 1, 0]
        assert members.masks(ids, d.COMPACT_MASK, True).tolist() == [2, 3, 0]

    def test_no_members(self):
        members = _members([])
        assert members.masks(np.array([1]), d.COMPACT_MASK, True).tolist() == [0]
        assert members.pages(np.array([1]), d.COMPACT_MASK) == {}


# A white dwarf of each atmosphere, which SIMBAD types a white dwarf, and a
# fit of a star that is none (star indexes of `_stars`, out of every system).
SIMBAD_WHITE_DWARFS = (6, 7)
WHITE_DWARFS = {
    6: {"pwd": 0.99, "mass_h": 0.6, "mass_he": 0.5, "spectral_class": "DA"},
    7: {"pwd": 0.99, "mass_h": 0.8, "mass_he": 0.7, "spectral_class": "DB"},
    8: {"pwd": 0.01, "mass_h": 1.2, "mass_he": 1.1, "spectral_class": None},
}
# The commit sets the light travel time, which the test registry takes as given.
GALAXIES = [
    galaxy(266.4, -29.0, 8277.0, key="milky-way", name="Milky Way")
    | {"light_travel_time": 27_000.0},
    # A satellite of the Milky Way.
    galaxy(80.9, -69.8, 50_000.0, name="LMC", morphology="SBm", parent=("galaxy", 0))
    | {"light_travel_time": 163_000.0},
    galaxy(150.0, 2.0, 20e6, name="Far", morphology="E") | {"light_travel_time": 65e6},
]
NEBULAE = [
    nebula(10.0, 5.0, 100.0, class_="dark nebula", axes=(600.0, 300.0))
    | {"opacity_class": 5},
    nebula(11.0, 5.0, 1000.0, class_="dark nebula", axes=(60.0, 60.0))
    | {"opacity_class": 2},
    nebula(12.0, 5.0, None, class_="planetary nebula", axes=(10.0, 10.0)),
]


def _charts(out) -> dict[str, list[dict]]:
    reader = ExportReader(out / "v1" / "x")
    members = d.Members(reader)
    scan_metadata(reader, [members])
    return d.build_distributions(reader, members)


class TestBuild:
    """The charts of a served extrasolar export."""

    @pytest.fixture
    def served(self, tmp_path, monkeypatch):
        # DORMANT holds a black hole of 9.6 M☉, XRAY_ROOT one whose mass is
        # the middle of a range.
        stars = _stars()
        for n in SIMBAD_WHITE_DWARFS:
            stars[n] |= {"simbad_otype": "WD*"}
        built = write_registry(
            tmp_path / "reg",
            stars,
            systems=[*SYSTEMS, DORMANT, XRAY_ROOT],
            galaxies=GALAXIES,
            nebulae=NEBULAE,
            white_dwarf_fits=WHITE_DWARFS,
            xray_binaries={
                ("node", XRAY_AT): XRAY_ROW,
                20: {"kind": "high-mass", "compact_type": "neutron star"},
                # A paper finds a star where the catalogue has a compact object.
                21: {"kind": "high-mass", "compact_type": "star"},
            },
        )
        monkeypatch.setattr(build, "home_galaxy", lambda _registry: built.galaxies[0])
        out = tmp_path / "out"
        export_extrasolar(built.root, out, workers=1, cultures_dir=tmp_path / "none")
        monkeypatch.setattr(d, "MIN_VALUES", 1)
        return built, out

    @staticmethod
    def _chart(found, page, key):
        return next(chart for chart in found[page] if chart["key"] == key)

    def test_every_chart_of_the_served_tables(self, served):
        _, out = served
        found = _charts(out)
        mass = self._chart(found, WHITE_DWARF_PAGE, "white_dwarf_mass")
        # The DB white dwarf has the helium fit's mass; the fit of a star
        # that is no white dwarf counts on no page.
        assert mass["edges"] == [0.6, 0.65, 0.7, 0.75]
        assert mass["counts"] == [1, 0, 1]
        classes = self._chart(found, WHITE_DWARF_PAGE, "white_dwarf_class")
        assert classes["labels"] == ["DA", "DB"]
        holes = self._chart(found, STELLAR_PAGE, "black_hole_mass")
        assert holes["counts"] == [1] and holes["edges"] == [5.623, 10.0]
        binaries = self._chart(found, XRB_PAGE, "x_ray_binary_compact_object")
        assert binaries["labels"] == ["black-hole", "neutron-star"]
        assert binaries["counts"] == [1, 1]
        times = self._chart(found, GALAXIES_SLUG, "galaxy_light_travel_time")
        assert sum(times["counts"]) == 3
        sizes = self._chart(found, NEBULAE_SLUG, "nebula_size")
        assert sum(sizes["counts"]) == 2
        opacity = self._chart(found, "nebula-dark", "nebula_opacity_class")
        assert opacity == {
            "key": "nebula_opacity_class",
            "labels": ["2", "5"],
            "counts": [1, 1],
        }
        assert "nebula-planetary" not in found
        assert PLANETS_SLUG not in found

    def test_a_satellite_is_on_the_page_of_its_metadata_mask(self, served):
        _, out = served
        found = _charts(out)
        times = {page: sum(charts[0]["counts"]) for page, charts in found.items()}
        assert times[GALAXIES_SLUG] == 3
        assert times["galaxy-satellite"] == 1

    def test_the_stamp_has_the_tokens_of_the_tables(self, served):
        _, out = served
        stamp = d.served_distributions_stamp(out)
        assert stamp is not None
        tables = ExportReader(out / "v1" / "x").metadata["tables"]
        assert stamp["tables"] == {
            slug: tables[slug]["token"] for slug in stamp["tables"]
        }
        assert {WHITE_DWARF_FIT.slug, METADATA.slug} <= set(stamp["tables"])

    def test_no_served_export(self, tmp_path):
        assert d.served_distributions_stamp(tmp_path / "none") is None
