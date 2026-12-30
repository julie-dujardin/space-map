"""Ranking a body's candidate maps against each other.

The ranking decides which picture is a body's own bundle and which are the
fallbacks beside it, so getting it wrong either loses a map or moves one that
is already published.
"""

from collections import Counter
from typing import Any, ClassVar

import pytest

from space_map_data.constants.manifests import join_credits
from space_map_data.constants.manifests.textures import (
    ALT_INFIX,
    LAYER_INFIX,
    check_heights,
    check_impressions,
    check_layer,
    layer_files,
    layer_grid,
    load_entries,
    rank_by_body,
)


def _entry(body, file, **kw):
    return {"body": body, "file": file, "type": "cylindrical", **kw}


LAYER: dict[str, Any] = {
    "variant": "gedr",
    "layer": {"kind": "fields", "name": "emissivity"},
}


def _scaled(scale: object) -> dict:
    return {"layer": {**LAYER["layer"], "scale": scale}}


# The box of a chart on its scan.
BOX = [0, 0, 2, 2]
STOPS = [[-9000, "#682667"], [0, "#f3fe26"]]
CLASSES = [
    {"colour": "#ca9475", "label": "Middle Noachian highland unit"},
    {"colour": "#80cc28", "label": "Late Hesperian lowland unit"},
]
ENDS = {"ends": ["weaker", "stronger"], "colours": ["#000000", "#ff0000"]}


def _band_depth(**change: object) -> dict:
    return _scaled({"stops": STOPS}) | {
        "colour_from_scale": True,
        "tiles": False,
        "file": "cube.fit",
        "grid": [["cube.fit", "wavelengths.fit", "geometry.fit"]],
        "values": {
            "shape": [2, 4],
            "band_depth": {
                "band_um": [1.9, 2.1],
                "continuum_um": [1.7, 1.8],
                "filter_deg": 1,
                "noise": [0.1],
            }
            | change,
        },
    }


def _reduced(**change: object) -> dict:
    return _scaled(ENDS) | {
        "colour_from_scale": True,
        "tiles": False,
        "download_url": "https://maps.test/large.tif",
        "values": {"ends": [0, 1], "scale": 100},
        "reduced": {"step": 20, "nodata": 0, "valid": [0, 0.6]} | change,
    }


class TestCheckLayer:
    def test_accepts_a_layer_and_an_entry_without_one(self):
        check_layer(_entry("naif-499", "gedr.tif", **LAYER), "x")
        check_layer(_entry("naif-499", "mars.tif"), "x")

    def test_accepts_a_band_depth(self):
        check_layer(_entry("naif-901", "x", **LAYER) | _band_depth(), "x")

    def test_accepts_a_reduced_file(self):
        check_layer(_entry("naif-301", "x", **LAYER) | _reduced(), "x")

    @pytest.mark.parametrize(
        "scale",
        [
            {"unit": "metre", "stops": STOPS},
            {"stops": STOPS},
            {"log": True, "stops": [[0.5, "#682667"], [300, "#f3fe26"]]},
            {"ends": ["iron-poor", "iron-rich"], "colours": ["#000000", "#ff0000"]},
            {"classes": CLASSES},
        ],
    )
    def test_accepts_a_scale(self, scale):
        check_layer(_entry("naif-499", "gedr.tif", **LAYER) | _scaled(scale), "x")

    def test_a_relief_layer_is_on_a_height_map(self):
        entry = _entry("naif-499", "dem.tif") | {"type": "cylindrical_displacement"}
        relief = {"kind": "relief", "name": "elevation"}
        scale = {"unit": "kilometre", "stops": STOPS}
        check_layer(entry | {"layer": relief | {"scale": scale}}, "x")
        for bad in ({}, {"scale": {"unit": "metre", "stops": STOPS}}):
            with pytest.raises(ValueError, match="in kilometres"):
                check_layer(entry | {"layer": relief | bad}, "x")
        with pytest.raises(ValueError, match="on a height map"):
            check_layer(entry | {"layer": LAYER["layer"]}, "x")
        with pytest.raises(ValueError, match="is not `log`"):
            log = {
                "unit": "kilometre",
                "log": True,
                "stops": [[1, "#000000"], [2, "#ffffff"]],
            }
            check_layer(entry | {"layer": relief | {"scale": log}}, "x")
        good = entry | {"layer": relief | {"scale": scale}}
        with pytest.raises(ValueError, match="entry of the tiers"):
            check_layer(good | {"tiles": "only"}, "x")
        with pytest.raises(ValueError, match="not for a relief"):
            check_layer(good | {"colour_from_scale": True}, "x")

    def test_what_an_entry_says_of_gaps_in_its_heights(self):
        entry = _entry("naif-499", "dem.tif") | {"type": "cylindrical_displacement"}
        for good in ({}, {"null_km": 0}, {"null_km": 445.9}, {"repair_gaps": True}):
            check_heights(entry | good, "x")
        for bad, reason in (
            ({"null_km": "0"}, "a height in km"),
            ({"null_km": True}, "a height in km"),
            ({"null_km": None}, "a height in km"),
            ({"null_km": 0, "insets": []}, "with `insets`"),
            ({"null_km": 0, "patches": []}, "with `patches`"),
            ({"null_km": 0, "repair_gaps": True}, "for a height map"),
            ({"null_km": 0, "type": "cylindrical"}, "for a height map"),
            ({"repair_gaps": False}, "true or left out"),
        ):
            with pytest.raises(ValueError, match=reason):
                check_heights(entry | bad, "x")

    def test_a_relief_of_whole_radii_names_its_datum(self):
        entry = _entry("naif-499", "dem.tif") | {"type": "cylindrical_displacement"}
        relief = {
            "kind": "relief",
            "name": "elevation",
            "scale": {"unit": "kilometre", "stops": STOPS},
        }
        datum = {"equatorial_radius_km": 482.1, "polar_radius_km": 445.9}
        radii = entry | {"absolute_radius": True}
        check_layer(radii | {"layer": relief | {"datum": datum}}, "x")
        for bad in (
            radii | {"layer": relief},
            entry | {"layer": relief | {"datum": datum}},
        ):
            with pytest.raises(ValueError, match="goes with `absolute_radius"):
                check_layer(bad, "x")
        for bad in ({"equatorial_radius_km": 482.1}, datum | {"polar_radius_km": 0}):
            with pytest.raises(ValueError, match="a `datum` has"):
                check_layer(radii | {"layer": relief | {"datum": bad}}, "x")
        with pytest.raises(ValueError, match="maybe a `scale`"):
            layer = LAYER["layer"] | {"datum": datum}
            check_layer(_entry("naif-499", "map.tif") | {"layer": layer}, "x")

    def test_only_plain_values_have_a_pyramid(self):
        entry = _entry("naif-499", "gedr.tif", **LAYER) | _scaled({"stops": STOPS})
        entry["colour_from_scale"] = True
        sample = {"shape": [2, 4], "sample": "<f4"}
        plain = sample | {"scale": 0.1, "nodata": 0, "south_first": True}
        for good in ({}, {"tiles": False}, {"values": plain}):
            check_layer(entry | good, "x")
        for name, bad in (
            ("column", {"values": {"shape": [2, 4], "column": 2}}),
            ("facets", {"values": {"shape": [2, 4], "facets": "VALUE"}}),
            ("max", {"values": sample | {"max": 15}}),
            ("blank_lats", {"values": sample | {"blank_lats": [[1, 2]]}}),
            ("masks", {"masks": ["b.tif"]}),
            ("insets", {"insets": []}),
        ):
            with pytest.raises(ValueError, match=f"`{name}` needs `tiles: false`"):
                check_layer(entry | bad, "x")
            check_layer(entry | bad | {"tiles": False}, "x")
        with pytest.raises(ValueError, match="no other builder"):
            check_layer(entry | {"tiles": "external"}, "x")

    @pytest.mark.parametrize("variant", ["themis_night", "x_clouds", "", 7])
    def test_a_variant_is_a_slug(self, variant):
        for entry in (_entry("naif-499", "a.tif"), _entry("a", "b", **LAYER)):
            with pytest.raises(ValueError, match="is not a slug"):
                check_layer(entry | {"variant": variant}, "x")

    def test_a_fallback_has_a_variant_and_is_not_a_layer(self):
        good = _entry("naif-701", "a.tif", variant="nasa3d", fallback_only=True)
        check_layer(good, "x")
        for bad in ({"fallback_only": False}, {"variant": None}, LAYER):
            with pytest.raises(ValueError, match="fallback_only"):
                check_layer(good | bad, "x")

    def test_a_flat_only_map_is_the_best_map_of_a_body(self):
        good = _entry("spkid-20000433", "a.jpg", flat_only=True)
        check_layer(good, "x")
        height = {"type": "cylindrical_displacement"}
        for bad in ({"flat_only": False}, {"variant": "stooke"}, height, LAYER):
            with pytest.raises(ValueError, match="flat_only"):
                check_layer(good | bad, "x")

    def test_the_legend_of_a_map_of_units_names_each_of_them(self):
        layer = {"kind": "geology", "name": "geologic-map"}
        units = {"member": "a.shp", "column": "Unit", "colours": {"mNh": "#ca9475"}}
        entry = _entry("naif-499", "gis.zip", variant="geology") | {"tiles": False}
        entry |= {"units": units, "layer": layer | {"scale": {"classes": CLASSES}}}
        with pytest.raises(ValueError, match="are not the units"):
            check_layer(entry, "x")
        units["colours"] |= {"lHl": "#80cc28", "NoData": "#484848"}
        check_layer(entry, "x")
        # Two units of one colour have a class each.
        units["colours"]["eHl"] = "#80cc28"
        with pytest.raises(ValueError, match="are not the units"):
            check_layer(entry, "x")

    def test_a_historical_map_needs_no_observers(self):
        layer = {"kind": "historical", "name": "chart"}
        check_layer(_entry("naif-499", "a.tif", variant="usaf", layer=layer), "x")

    @pytest.mark.parametrize(
        ("change", "message"),
        [
            ({"layer": {"kind": "sonar", "name": "a"}}, "is not one of"),
            ({"layer": {"kind": "fields"}}, "a `kind`, a `name`"),
            (_scaled({"unit": "metre"}), "a scale has `stops`"),
            (_scaled({"unit": "m/s", "stops": STOPS}), "not a unit key"),
            (_scaled({"unit": "metre", "stops": STOPS[::-1]}), "do not ascend"),
            (_scaled({"unit": "metre", "stops": STOPS[:1]}), "two or more"),
            (_scaled({"unit": "metre", "stops": [["0", "#ffffff"]]}), "a scale stop"),
            (_scaled({"unit": "metre", "stops": [STOPS[0], [0, "red"]]}), "#rrggbb"),
            (_scaled({"log": True, "stops": STOPS}), "stops above 0"),
            (_scaled({"ends": ["low"], "colours": ["#000000"] * 2}), "two slugs"),
            (_scaled({"classes": CLASSES[:1]}), "two or more"),
            (_scaled({"classes": [*CLASSES, {"colour": "#000000"}]}), "a scale class"),
            (_scaled({"classes": CLASSES}) | {"colour_from_scale": True}, "of values"),
            ({"units": {"member": "a.tif"}}, "`units` needs `tiles: false`"),
            ({"units": {"member": "a.shp", "column": "Unit"}}, "`units` has"),
            ({"layer": {"kind": "fields", "name": "Radio heat"}}, "not a slug"),
            ({"variant": None}, "needs a `variant`"),
            ({"colour_from_scale": True}, "needs a `scale`"),
            ({"layer": None, "colour_from_scale": True}, "is for a layer"),
            ({"values": {"shape": [2, 4]}}, "one of sample, column"),
            ({"values": {"shape": [2, 4], "sample": "<f4"}}, "`values` needs"),
            ({"values": {"shape": [2, 4], "harmonics": {}}}, "a `radius_km`"),
            ({"values": {"shape": [2, 4], "gravity": {}}}, "a `max_degree`"),
            (
                {
                    "values": {
                        "shape": [2, 4],
                        "gravity": {"max_degree": 9, "ellipsoid": "WGS84"},
                    }
                },
                "maybe `ellipsoid: GRS80`",
            ),
            ({"values": {"shape": [2, 4], "band_depth": {}}}, "has `band_um`"),
            (_band_depth(noise=[0.1, 0.2]), "3 files for each `noise`"),
            (_band_depth(noise=0.1), "3 files for each `noise`"),
            (_band_depth(noise=[]) | {"grid": []}, "3 files for each `noise`"),
            (_band_depth(band_um=[2.1, 1.9]), "are \\[low, high\\]"),
            (_band_depth(continuum_um=[1.8, 1.7]), "are \\[low, high\\]"),
            (_band_depth() | {"file": "other.fit"}, "first of the `grid`"),
            (_band_depth() | _scaled(ENDS), "needs `ends` of `values`"),
            (_reduced() | {"values": {"scale": 100}}, "needs `ends` of `values`"),
            (_reduced() | {"values": {}}, "has a `shape`"),
            (_reduced(step=1), "is a number of rows"),
            (_reduced(valid=[1, 0]), "is \\[lowest, highest\\]"),
            (_reduced(rows=3), "has a `step`"),
            ({"reduced": {"step": 2, "nodata": 0}}, "needs `colour_from_scale`"),
            ({"masks": ["b.tif"]}, "for a map of values"),
            (_reduced() | {"masks": "b.tif"}, "are files"),
            ({"values": {"shape": [2, 4], "label": "fits"}}, "is `pds3`"),
            (
                {"values": {"shape": [2, 4], "label": "pds3", "corners": True}},
                "is for a `column`",
            ),
            *(
                ({"values": {"shape": [2, 4]} | form | test}, "take no `nodata`")
                for form in ({"dataset": "data"}, {"sample": "u1", "corners": True})
                for test in ({"nodata": 0}, {"max": 9})
            ),
            (
                {"values": {"shape": [2, 4], "sample": "u1", "blank_lats": [[9, 1]]}},
                "pairs of",
            ),
            (
                _scaled({"stops": STOPS})
                | {"colour_from_scale": True, "tiles": False, "grid": [["a.tif"]]},
                "needs their `label`",
            ),
            (
                {"values": {"shape": [2, 4], "sample": "u1", "ends": [3, 3]}},
                "are two values",
            ),
            (
                _scaled({"stops": STOPS})
                | {
                    "colour_from_scale": True,
                    "tiles": False,
                    "values": {"shape": [2, 4], "sample": "u1", "ends": [9, 1]},
                },
                "a `scale` with `ends`",
            ),
            ({"layer": {"kind": "relief", "name": "elevation"}}, "on a height map"),
            ({"tiles": "only"}, "with tiers"),
            ({"type": "cylindrical_monthly"}, "with tiers"),
            ({"projection": "mercator", "lat_range": [-60, 60]}, "`crop` box"),
            ({"crop": BOX}, "needs a `lat_range`"),
            ({"crop": BOX, "projection": "conic"}, "unknown projection"),
            ({"crop": BOX, "projection": "orthographic"}, "needs a `centre`"),
            ({"crop": BOX, "lat_range": [0, 9], "centre": [0, 0]}, "a round map"),
            ({"crop": BOX, "lat_range": [0, 9], "turn": 20}, "by any angle"),
            ({"crop": BOX, "lat_range": [0, 9], "sheets": [{}]}, "`crop` box"),
            ({"dead_columns": [[0, 1]], "tiles": False}, "a map of values"),
            (
                _scaled({"stops": STOPS})
                | {"colour_from_scale": True, "dead_columns": [[0, 1]]},
                "with `tiles: false`",
            ),
            ({"crop": BOX, "lat_range": [0, 9], "insets": []}, "no `insets`"),
            ({"crop": BOX, "lat_range": [0, 9], "brightness": []}, "no `brightness`"),
            ({"blank_columns": [[0, 1]]}, "`crop` box"),
            *(
                (
                    {"crop": BOX, "lat_range": [0, 9], "blank_columns": runs},
                    r"runs of \[first, last\]",
                )
                for runs in (None, 3, [0, 1], [[0]], [[0, 1, 2]], [[-1, 4]], [[0, 1.5]])
            ),
            (
                _scaled({"stops": STOPS})
                | {"colour_from_scale": True, "dead_column": 0},
                "are their `nodata`",
            ),
            ({"layer": None, "crop": [0, 1], "lat_range": [0, 9]}, "`crop` box"),
            ({"layer": None, "units": {"member": "a.tif"}}, "`units` needs"),
        ],
    )
    def test_refuses_a_bad_layer(self, change, message):
        with pytest.raises(ValueError, match=message):
            check_layer(_entry("naif-499", "gedr.tif", **LAYER) | change, "x")


class TestCheckImpressions:
    """An extrasolar body has at most one artist's impression."""

    PLANET = "x-558442032-b-4"

    def _impression(self, body, file, **kw):
        return _entry(body, file, artist_impression=True, **kw)

    def test_refuses_a_second_impression(self):
        entries = [
            self._impression(self.PLANET, "a.jpg"),
            self._impression(self.PLANET, "b.jpg", variant="eyes"),
        ]
        with pytest.raises(ValueError, match=self.PLANET):
            check_impressions(entries)

    def test_accepts_one_with_its_siblings(self):
        check_impressions(
            [
                self._impression(self.PLANET, "a.jpg"),
                self._impression(self.PLANET, "g.jpg", type="cylindrical_glow"),
                self._impression(self.PLANET, "s.jpg", skip=True),
                self._impression("x-558442032-b-5", "b.jpg"),
            ]
        )

    def test_the_rule_is_for_extrasolar_bodies(self):
        check_impressions(
            [
                self._impression("naif-299", "a.jpg"),
                self._impression("naif-299", "b.jpg", variant="old"),
            ]
        )


class TestRankByBody:
    def test_sole_map_of_a_body_keeps_the_body_id(self):
        entries = [_entry("naif-499", "mars.tif")]
        assert rank_by_body(entries) == {"mars.tif": "naif-499"}

    def test_best_takes_the_body_id_and_the_rest_sit_beside_it(self):
        entries = [
            _entry("naif-299", "albers.tif", preference=10),
            _entry("naif-299", "usgs.tif", preference=5, variant="usgs"),
        ]
        assert rank_by_body(entries) == {
            "albers.tif": "naif-299",
            "usgs.tif": f"naif-299{ALT_INFIX}usgs",
        }

    def test_ranking_does_not_depend_on_manifest_order(self):
        entries = [
            _entry("naif-299", "usgs.tif", preference=5, variant="usgs"),
            _entry("naif-299", "albers.tif", preference=10),
        ]
        assert rank_by_body(entries)["albers.tif"] == "naif-299"

    def test_absent_preference_ranks_below_a_stated_one(self):
        entries = [
            _entry("naif-299", "unranked.tif", variant="other"),
            _entry("naif-299", "best.tif", preference=1),
        ]
        assert rank_by_body(entries)["best.tif"] == "naif-299"

    def test_an_alternate_without_a_variant_is_dropped(self):
        entries = [
            _entry("naif-299", "best.tif", preference=10),
            _entry("naif-299", "nameless.tif", preference=5),
        ]
        assert "nameless.tif" not in rank_by_body(entries)

    def test_a_layer_never_becomes_the_default(self):
        layer = _entry("naif-499", "gedr.tif", preference=99, **LAYER)
        entries = [layer, _entry("naif-499", "mars.tif")]
        assert rank_by_body(entries) == {
            "gedr.tif": f"naif-499{LAYER_INFIX}gedr",
            "mars.tif": "naif-499",
        }
        assert rank_by_body([layer]) == {"gedr.tif": f"naif-499{LAYER_INFIX}gedr"}

    def test_two_maps_do_not_share_a_file(self):
        entries = [_entry("naif-499", "a.tif"), _entry("naif-499", "a.tif", **LAYER)]
        with pytest.raises(ValueError, match="the file of two maps"):
            rank_by_body(entries)

    def test_two_maps_of_a_body_do_not_share_a_variant(self):
        layer = _entry("naif-499", "a.tif", **LAYER)
        assert len(rank_by_body([layer, layer | {"body": "x", "file": "b.tif"}])) == 2
        with pytest.raises(ValueError, match="two maps of variant 'gedr'"):
            rank_by_body([layer, layer | {"file": "b.tif"}])

    def test_skipped_entries_never_rank(self):
        entries = [
            _entry("naif-299", "best.tif", preference=10),
            _entry("naif-299", "dropped.tif", preference=99, variant="x", skip=True),
        ]
        assert rank_by_body(entries) == {"best.tif": "naif-299"}

    def test_tile_only_entries_never_rank(self):
        """A pyramid source must not displace the map the tiers come from."""
        entries = [
            _entry("naif-499", "viking-925m.tif"),
            _entry("naif-499", "viking-232m.tif", preference=5, tiles="only"),
        ]
        assert rank_by_body(entries) == {"viking-925m.tif": "naif-499"}

    def test_entry_with_tiers_and_tiles_still_ranks(self):
        entries = [_entry("naif-301", "moon.tif", tiles=True)]
        assert rank_by_body(entries) == {"moon.tif": "naif-301"}

    def test_sibling_layers_do_not_compete_with_the_surface(self):
        entries = [
            _entry("naif-399", "earth.tif"),
            _entry("naif-399", "night.tif", type="cylindrical_night_lights"),
        ]
        assert rank_by_body(entries) == {"earth.tif": "naif-399"}


def test_a_type_of_layer_is_of_one_kind_on_all_worlds(tmp_path):
    """The variant is the type that a reader of the export chooses a map by."""
    kinds: dict[str, str] = {}
    for entry in load_entries(tmp_path):
        if (layer := entry.get("layer")) and (variant := entry.get("variant")):
            assert kinds.setdefault(variant, layer["kind"]) == layer["kind"], variant
    assert len(kinds) > 1


def test_a_body_has_one_layer_of_a_type(tmp_path):
    """A relief has no variant: its type is `elevation`."""
    types = [
        (entry["body"], entry.get("variant", "elevation"))
        for entry in load_entries(tmp_path)
        if entry.get("layer") and not entry.get("skip")
    ]
    assert [key for key, count in Counter(types).items() if count > 1] == []
    assert ("naif-499", "elevation") in types


class TestJoinCredits:
    """The works that a manifest entry of several lists."""

    AGU: ClassVar[dict] = {"organisation": "AGU", "source": "https://example.org/a"}
    USGS: ClassVar[dict] = {"organisation": "USGS", "source": "https://example.org/b"}

    def test_the_joined_credit_names_every_work(self):
        entry = {"body": "naif-501", "credits": [self.AGU, self.USGS]}
        join_credits(entry, "test")
        assert entry["organisation"] == "AGU, USGS"
        assert entry["source"] == self.AGU["source"]
        assert entry["credits"] == [self.AGU, self.USGS]

    def test_refuses_a_second_statement_of_the_credit(self):
        entry = {"organisation": "AGU", "credits": [self.AGU, self.USGS]}
        with pytest.raises(ValueError, match="is in its `credits`"):
            join_credits(entry, "test")

    def test_refuses_a_list_of_one(self):
        with pytest.raises(ValueError, match="two or more"):
            join_credits({"credits": [self.AGU]}, "test")


class TestLayerFiles:
    """The files a pyramid layer names, and where each one is fetched from."""

    QUADS: ClassVar[dict[str, Any]] = {
        "dir": "ctx",
        "lat_range": [-8, 8],
        "quads": {
            "step_deg": 4,
            "file": "ctx_E{lon}_N{lat}.tif",
            "archive": "https://maps.test/ctx_E{lon}_N{lat}.zip",
        },
    }

    def test_single_file_and_its_link(self):
        layer = {"file": "dem.tif", "download_url": "https://maps.test/dem.tif"}
        assert layer_files(layer) == [("dem.tif", "https://maps.test/dem.tif")]
        assert layer_grid(layer) == [["dem.tif"]]

    def test_listed_grid_is_fetched_from_one_directory(self):
        layer = {"grid": [["nw.img", "ne.img"]], "download_dir": "https://maps.test/d"}
        assert layer_files(layer) == [
            ("nw.img", "https://maps.test/d/nw.img"),
            ("ne.img", "https://maps.test/d/ne.img"),
        ]

    def test_quads_run_north_to_south_then_west_to_east(self):
        grid = layer_grid(self.QUADS)
        assert (len(grid), len(grid[0])) == (4, 90)
        assert grid[0][:2] == ["ctx/ctx_E-180_N04.tif", "ctx/ctx_E-176_N04.tif"]
        assert grid[-1][-1] == "ctx/ctx_E176_N-08.tif"

    def test_quad_names_pad_the_degrees_and_sign_only_the_negative(self):
        names = dict(layer_files(self.QUADS))
        assert names["ctx/ctx_E000_N00.tif"] == "https://maps.test/ctx_E000_N00.zip"
        assert "ctx/ctx_E-004_N-04.tif" in names and "ctx/ctx_E076_N04.tif" in names
