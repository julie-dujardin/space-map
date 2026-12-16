"""Tests for the scatter plots of the extrasolar kind pages."""

import gzip
import json
import math

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.export.extrasolar.build import export_extrasolar
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.groups import kind_plots, star_family
from space_map_data.export.groups.kind_pages import scan_metadata
from space_map_data.export.groups.kind_plots import (
    FamilySets,
    KindPlots,
    galaxy_values,
    minimum_companion_mass,
    sigma_and_diameter,
    unit_hash,
)
from space_map_data.export.names import Names
from space_map_data.export.notable import NotableObject
from space_map_data.export.objects.stars import StarObject
from space_map_data.extrasolar.tables import BLACK_HOLE_MASS
from tests.extrasolar.export_registry import (
    galaxy,
    nebula,
    pulsar,
    star,
    write_registry,
)
from tests.extrasolar.test_export_systems import (
    DORMANT,
    KEPLER_16,
    SYSTEMS,
    WHITE_DWARF,
    XRAY_AT,
    XRAY_ROOT,
    XRAY_ROW,
    _stars,
)


class TestHash:
    """The hash that picks the members a page lights."""

    def test_it_is_uniform_and_fixed(self):
        ids = np.arange(1, 20001, dtype=np.int64) << 29
        share = unit_hash(ids)
        assert ((share >= 0) & (share < 1)).all()
        assert abs(share.mean() - 0.5) < 0.01
        assert (unit_hash(ids) == share).all()


class TestTree:
    """The families that light a point beyond the background."""

    def test_a_family_lights_the_share_it_keeps(self):
        tree = kind_plots._Tree("m", ("a", "b", None), np.array([1.0, 0.5, 0.0]))
        allowed = tree.allowed(np.array([0.0, 0.2, 0.5, 0.7, 0.99]))
        assert allowed.tolist() == [3, 3, 1, 1, 1]

    def test_a_family_with_few_members_lights_all(self):
        tree = kind_plots._tree(
            "m",
            [
                {"slug": "small", "published": 20, "estimated": 0},
                {"slug": "large", "published": 10, "estimated": 6000},
                {"slug": "pageless", "published": 5, "estimated": 0},
            ],
            lambda e: None if e["slug"] == "pageless" else e["slug"],
        )
        assert tree.keep.tolist() == [1.0, kind_plots.FAMILY_SAMPLE / 6010, 0.0]


class TestFamilySets:
    """The pages that a point lights, each distinct set once."""

    def test_sets(self):
        sets = FamilySets()
        assert sets.index([], []) is None
        first = sets.index(["star-giant", "star-red-giant"], ["star-giant"])
        assert sets.index(["star-red-giant", "star-giant"], []) == first
        assert sets.index([], ["star-dwarf"]) == 1
        assert sets.sets == [
            {"published": ["star-giant", "star-red-giant"], "estimated": []},
            {"published": [], "estimated": ["star-dwarf"]},
        ]

    def test_masks(self):
        sets = FamilySets()
        pages = ("star-a", None, "star-c")
        found = sets.of_masks(
            pages, np.array([1, 0, 5, 1], np.uint64), np.array([0, 0, 2, 4], np.uint64)
        )
        assert found[1] is None
        assert [sets.sets[i or 0] for i in (found[0], found[2], found[3])] == [
            {"published": ["star-a"], "estimated": []},
            {"published": ["star-a", "star-c"], "estimated": []},
            {"published": ["star-a"], "estimated": ["star-c"]},
        ]


class TestValues:
    """The values that the plots derive."""

    def test_the_minimum_companion_mass(self):
        # PSR J0437-4715: ATNF's MINMASS is 0.14 M☉.
        found = minimum_companion_mass(
            np.array([3.36671, np.nan]), np.array([5.741, 1.0])
        )
        assert found[0] == pytest.approx(0.140, abs=0.002)
        assert math.isnan(found[1])
        f = (
            4
            * math.pi**2
            * 3.36671**3
            / (kind_plots.SOLAR_MASS_SECONDS * (5.741 * 86400) ** 2)
        )
        assert found[0] ** 3 / (kind_plots.PULSAR_MASS + found[0]) ** 2 == (
            pytest.approx(f)
        )

    def test_the_minimum_mass_of_a_massive_companion(self):
        # Be-star pulsars such as PSR B1259-63 have f near the pulsar mass.
        f = np.logspace(-6, 2, 2000)
        period = np.full(f.size, 100.0)
        x = (
            f * kind_plots.SOLAR_MASS_SECONDS * (period * 86400) ** 2 / (4 * math.pi**2)
        ) ** (1 / 3)
        found = minimum_companion_mass(x, period)
        assert (found > 0).all()
        assert found**3 / (kind_plots.PULSAR_MASS + found) ** 2 == pytest.approx(f)

    def test_sigma_and_diameter(self):
        rows = pa.table(
            {
                "flux_1ghz": [1.0, 1.0, 1.0],
                "flux_1ghz_lower_limit": [False, True, None],
                "major_axis": [60.0, 60.0, 60.0],
                "minor_axis": [30.0, 30.0, None],
                "adopted_distance": [1000.0, 1000.0, None],
            }
        )
        sigma, diameter = sigma_and_diameter(rows)
        arcsec = math.pi / 180 / 3600
        assert sigma[0] == pytest.approx(1e-26 / (math.pi / 4 * 1800 * arcsec**2))
        assert diameter[0] == pytest.approx(1000 * math.sqrt(1800) * arcsec)
        assert math.isnan(sigma[1])
        assert sigma[2] == pytest.approx(1e-26 / (math.pi / 4 * 3600 * arcsec**2))
        assert math.isnan(diameter[2])

    def test_galaxy_values(self):
        # A galaxy of the survey's g and r, a dwarf whose survey r is a part
        # of it and whose V is the LVDB's, and one with no r.
        rows = pa.table(
            {
                "g_mag": [15.0, 20.5, 15.0],
                "r_mag": [14.5, 20.0, None],
                "adopted_distance": [1e7, 1e6, 1e7],
                "z": [0.0, 0.0, 0.0],
                "w1_mag": pa.array([None] * 3, pa.float32()),
                "w1_partial": pa.array([None] * 3, pa.bool_()),
                "ks_mag": pa.array([None] * 3, pa.float32()),
                "ks_estimated": pa.array([None] * 3, pa.bool_()),
                "v_mag": [None, 10.0, None],
                "morphological_type": [None, "dSph", None],
            }
        )
        values = galaxy_values(rows)
        assert values["g_r"][0] == pytest.approx(0.5, abs=0.01)
        # Within the K-correction at 10 Mpc.
        assert values["abs_r"][0] == pytest.approx(14.5 - 5 * 6, abs=0.02)
        colour = values["g_r"][1]
        assert values["abs_r"][1] == pytest.approx(
            10.0 - 0.045 - 0.371 * colour - 5 * 5, abs=0.01
        )
        assert math.isnan(values["abs_r"][2])


class TestPages:
    """The plots of each page."""

    def test_a_page_has_the_plots_it_belongs_to_and_lights(self, monkeypatch):
        monkeypatch.setattr(kind_plots, "MIN_LIT", 1)
        plots = KindPlots()
        plots.add(
            kind_plots.X_RAY_BINARY_FILE,
            {
                "id": [1, 2, 3],
                "orbital_period": [1.0, 2.0, None],
                "spin_period": [1.0, None, 3.0],
                "donor_mass": [None, 1.0, 1.0],
                "family_set": [0, 1, 1],
                "family_sets": [
                    {"published": ["star-high-mass-x-ray-binary"], "estimated": []},
                    {
                        "published": ["star-low-mass-x-ray-binary"],
                        # A binary's black hole: the plot is not the page's.
                        "estimated": ["star-black-hole"],
                    },
                ],
            },
        )
        assert plots.pages == {
            "star-high-mass-x-ray-binary": ["x-ray-binary-corbet"],
            "star-low-mass-x-ray-binary": ["x-ray-binary-donor"],
        }

    def test_an_estimate_lights_no_point(self):
        plots = KindPlots()
        plots.add(
            kind_plots.PLANET_FILE,
            {
                "id": ["x-1", "x-2"],
                "mass": [1.0, 2.0],
                "mass_flag": [0, 0],
                "radius": [1.0, 2.0],
                "radius_flag": [kind_plots.ESTIMATED, 0],
                "semi_major_axis": [1.0, 1.0],
                "semi_major_axis_flag": [0, 0],
                "family_set": [0, 0],
                "family_sets": [{"published": ["planet-hot-jupiter"], "estimated": []}],
            },
        )
        assert plots.lit["planet-hot-jupiter"] == {
            "planet-mass-radius": 1,
            "planet-mass-axis": 2,
        }

    def test_a_page_has_its_most_relevant_plots(self, monkeypatch):
        monkeypatch.setattr(kind_plots, "MAX_PLOTS", 1)
        plots = KindPlots()
        plots.lit = {
            "star-x-ray-binary": {"x-ray-binary-donor": 9, "x-ray-binary-corbet": 5}
        }
        assert plots.pages == {"star-x-ray-binary": ["x-ray-binary-corbet"]}

    def test_the_compact_object_page_alone_has_its_summary_plots(self):
        plots = KindPlots()
        many = kind_plots.MIN_LIT
        plots.lit = {
            "star-compact-object": {"pulsar-p-pdot": many},
            "star-white-dwarf": {"pulsar-p-pdot": many, "white-dwarf-teff-mass": many},
        }
        assert plots.pages == {
            "star-compact-object": ["pulsar-p-pdot"],
            "star-white-dwarf": ["white-dwarf-teff-mass"],
        }

    def test_a_page_has_a_plot_with_min_lit_points(self):
        plots = KindPlots()
        n = kind_plots.MIN_LIT
        plots.add(
            kind_plots.PULSAR_FILE,
            {
                "id": list(range(n)),
                "period": [1.0] * n,
                "period_derivative": [1e-15] * n,
                "binary_period": [1.0] + [None] * (n - 1),
                "companion_mass": [0.2] + [None] * (n - 1),
                "family_set": [0] * n,
                "family_sets": [{"published": ["star-pulsar"], "estimated": []}],
            },
        )
        assert plots.lit == {"star-pulsar": {"pulsar-p-pdot": n, "pulsar-companion": 1}}
        assert plots.pages == {"star-pulsar": ["pulsar-p-pdot"]}

    def test_a_root_page_has_the_background(self):
        plots = KindPlots()
        plots.add(
            kind_plots.STAR_FILE,
            {
                "id": [1],
                "bp_rp": [1.0],
                "abs_g": [4.0],
                "family_set": [None],
                "family_sets": [{"published": ["star-giant"], "estimated": []}],
                "extra": {
                    "id": [2],
                    "bp_rp": [1.0],
                    "abs_g": [3.0],
                    "family_set": [0],
                },
            },
            ["cat-stars"],
        )
        assert plots.lit == {"cat-stars": {"star-hr": 1}, "star-giant": {"star-hr": 1}}


def _read(path) -> dict:
    return json.loads(gzip.decompress(path.read_bytes()))


@pytest.fixture(scope="module")
def plots(tmp_path_factory):
    """The plots of an export of K dwarfs, star systems with an X-ray binary
    and a pair orbit, a pulsar, a white dwarf, galaxies and a supernova
    remnant."""
    tmp = tmp_path_factory.mktemp("plots")
    k_dwarfs = [star(10.0 + n, 5.0, g=9.0, simbad=True) for n in range(3)]
    built = write_registry(
        tmp / "reg",
        [*_stars(), *k_dwarfs],
        systems=[*SYSTEMS, DORMANT, XRAY_ROOT, KEPLER_16],
        pulsars=[pulsar(150.0, 10.0) | {"binary_period": 5.741}],
        xray_binaries={("node", XRAY_AT): XRAY_ROW},
        white_dwarf_fits={11: WHITE_DWARF | {"spectral_class": "DAV"}},
        galaxies=[
            galaxy(
                10.0,
                10.0,
                1e7,
                key="e",
                name="Elliptical",
                morphology="E",
                g_r=(15.0, 14.2),
            )
            | {"z": 0.0023, "z_frame": "heliocentric", "redshift_source": "hecate"},
            galaxy(
                11.0,
                10.0,
                2e7,
                key="s",
                name="Spiral",
                morphology="Sc",
                g_r=(16.0, 15.6),
            )
            | {"z": 0.0046, "z_frame": "heliocentric", "redshift_source": "hecate"},
        ],
        nebulae=[
            nebula(30.0, 5.0, 2000.0, class_="supernova remnant", axes=(600.0, 300.0))
            | {
                "flux_1ghz": 10.0,
                "flux_1ghz_lower_limit": False,
                "radio_source": "green-2024",
            },
        ],
    )
    out = tmp / "space-map-extrasolar"
    export_extrasolar(built.root, out, workers=1, cultures_dir=tmp / "none")
    reader = ExportReader(out / "v1" / "x")
    scan = kind_plots.PlotScan(reader)
    scan_metadata(reader, [scan])
    # The Stars page lists a K dwarf.
    listed = [NotableObject(f"x-{built.ids[-1]}", None, Names("K"), None, None)]
    # The spiral stands for M 31, an entry of the galaxy list with a colour;
    # the elliptical has an entry of a list key with none.
    entries = [
        StarObject(built.galaxies[1], "Andromeda", "Q2469", galaxy="m31"),
        StarObject(built.galaxies[0], "Elliptical", galaxy="ngc-253"),
    ]
    return built, scan.plots(listed, entries)


class TestKindPlots:
    """The plot files of an export."""

    def test_every_file(self, plots):
        _, found = plots
        assert set(found.files) == {
            plot.file
            for plot in kind_plots.PLOTS
            if plot.file != kind_plots.PLANET_FILE
        }
        for plot in kind_plots.PLOTS:
            content = found.files.get(plot.file)
            for block in (content, content and content.get("extra")):
                if block:
                    columns = ["id", "name", "family_set", plot.x, plot.y]
                    sizes = {len(block[c]) for c in columns if c in block}
                    assert len(sizes) == 1

    def test_the_star_plot(self, plots):
        built, found = plots
        plot = found.files[kind_plots.STAR_FILE]
        assert len(plot["bp_rp"]) == len(plot["abs_g"]) == len(plot["stage"])
        assert len(plot["id"]) == len(plot["name"]) == len(plot["family_set"])
        assert plot["named"][0]["id"] == "naif-10"
        assert plot["named"][1]["id"] == f"x-{built.ids[-1]}"
        assert all(
            type(v) is float
            for v in plot["named"][1].values()
            if v != plot["named"][1]["id"]
        )
        assert plot["distribution"] == "non-commercial"
        assert "star-hr" in found.lit["cat-stars"]
        lit = {
            slug
            for index in plot["family_set"]
            if index is not None
            for slug in plot["family_sets"][index]["published"]
        }
        assert "star-k-type-main-sequence" in lit
        assert all(list(found.lit[slug]) == ["star-hr"] for slug in lit)

    def test_the_pulsar_plot(self, plots):
        _, found = plots
        plot = found.files[kind_plots.PULSAR_FILE]
        assert plot["period"] == [0.5]
        assert plot["period_derivative"] == [1e-15]
        assert plot["binary_period"] == [5.741]
        # No projected semi-major axis: no companion mass.
        assert plot["companion_mass"] == [None]
        assert plot["companion_mass_flag"] == [None]
        assert list(found.lit["star-pulsar"]) == ["pulsar-p-pdot"]

    def test_the_x_ray_binary_plot(self, plots):
        built, found = plots
        plot = found.files[kind_plots.X_RAY_BINARY_FILE]
        assert plot["id"] == [built.nodes[XRAY_AT]]
        assert plot["name"] == ["IGR J18175-1530"]
        assert plot["orbital_period"] == [0.323]
        assert plot["donor_mass"] == [0.34]
        assert plot["spin_period"] == [None]
        pages = plot["family_sets"][plot["family_set"][0]]["published"]
        assert "star-low-mass-x-ray-binary" in pages
        # Its held black hole lights it on the black-hole pages.
        assert star_family.PAGES.slug("black-hole") in pages
        assert found.lit["star-low-mass-x-ray-binary"] == {"x-ray-binary-donor": 1}

    def test_the_white_dwarf_plot(self, plots):
        _, found = plots
        plot = found.files[kind_plots.WHITE_DWARF_FILE]
        assert (plot["teff"], plot["mass"]) == ([12000.0], [0.6])
        for slug in ("star-white-dwarf", "star-pulsating-white-dwarf"):
            assert list(found.lit[slug]) == ["white-dwarf-teff-mass"]

    def test_the_galaxy_plot(self, plots):
        _, found = plots
        plot = found.files[kind_plots.GALAXY_FILE]
        by_name = dict(zip(plot["name"], zip(plot["g_r"], plot["abs_r"])))
        g_r, abs_r = by_name["Elliptical"]
        assert g_r == pytest.approx(0.8, abs=1e-3)
        assert abs_r == pytest.approx(14.2 - 5 * math.log10(1e6 * 1.0023), abs=0.01)
        assert "galaxy-colour-magnitude" in found.lit["galaxy-elliptical"]
        assert "galaxy-colour-magnitude" in found.lit["cat-galaxies"]

    def test_the_galaxy_plot_names_the_listed_galaxies_with_a_colour(self, plots):
        built, found = plots
        plot = found.files[kind_plots.GALAXY_FILE]
        spiral = plot["name"].index("Spiral")
        assert plot["landmarks"] == {
            "id": [built.galaxies[1]],
            "name": ["Andromeda"],
            "g_r": [plot["g_r"][spiral]],
            "abs_r": [plot["abs_r"][spiral]],
        }

    def test_the_nebula_plot(self, plots):
        _, found = plots
        plot = found.files[kind_plots.NEBULA_FILE]
        assert len(plot["id"]) == 1
        assert plot["diameter"][0] == pytest.approx(
            2000 * math.sqrt(600 * 300) * math.pi / 180 / 3600, rel=1e-3
        )
        assert list(found.lit["nebula-supernova-remnant"]) == ["nebula-sigma-d"]
        assert list(found.lit["cat-nebulae"]) == ["nebula-sigma-d"]

    def test_the_system_plot(self, plots):
        _, found = plots
        plot = found.files[kind_plots.SYSTEM_FILE]
        assert plot["period"] == [41.08]
        assert plot["eccentricity"] == [0.1594]
        assert list(found.lit["cat-star-systems"]) == ["system-e-period"]

    def test_the_stamp_has_the_token_and_tier_of_each_table(self, plots, tmp_path):
        built, _ = plots
        out = built.root.parent / "space-map-extrasolar"
        stamp = kind_plots.served_kind_plots_stamp(out)
        assert stamp is not None
        assert set(stamp) == {table.slug for table in kind_plots.PLOTTED_TABLES}
        assert all(entry["token"] and entry["distribution"] for entry in stamp.values())
        assert kind_plots.served_kind_plots_stamp(tmp_path) is None

    def test_an_export_without_a_plotted_table_names_it(self, plots):
        built, _ = plots
        root = built.root.parent / "space-map-extrasolar" / "v1" / "x"
        metadata = json.loads((root / "metadata.json").read_text())
        del metadata["tables"][BLACK_HOLE_MASS.slug]
        with pytest.raises(FileNotFoundError, match=BLACK_HOLE_MASS.slug):
            kind_plots._plotted_tables(metadata, root)

    def test_the_files_round_trip(self, plots, tmp_path):
        _, found = plots
        kind_plots.write_kind_plots(tmp_path, found.files)
        for name, content in found.files.items():
            assert _read(tmp_path / "groups" / name) == content
