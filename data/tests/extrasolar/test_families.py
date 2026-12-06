"""Tests for the star families of the Metadata tiles."""

import numpy as np
import pyarrow as pa
import pytest

from space_map_data.constants.stars import families as rules
from space_map_data.extrasolar import families
from space_map_data.extrasolar.sources import xray_binaries
from space_map_data.extrasolar.tables import (
    POINT_SOURCE,
    PULSAR_TIMING,
    VINCENT_2024,
    WHITE_DWARF_FIT,
    X_RAY_BINARY,
)


def names(mask) -> set[str]:
    """The families of `mask`. The roots are in TestRoot only."""
    return {
        f
        for f in rules.FAMILIES
        if (mask & families.BIT[f]).any() and f not in rules.ROOTS
    }


def rows(*stars: dict) -> pa.Table:
    """Point source rows with only the columns that the families read."""
    schema = POINT_SOURCE.schema
    columns = [name for name in families.COLUMNS if name != "id"]
    return pa.table(
        {
            "id": pa.array(range(1, len(stars) + 1), pa.int64()),
            **{
                name: pa.array([s.get(name) for s in stars], schema.field(name).type)
                for name in columns
            },
        }
    )


def classify(*stars: dict, classes: list[str] | None = None):
    star_classes = pa.array(classes or ["star"] * len(stars), pa.string())
    published, estimated = families.masks(rows(*stars), star_classes)
    return [names(m) for m in published], [names(m) for m in estimated]


GIANT_FLAME = {"evolstage_flame": 600, "mass_flame": 1.5, "flags_flame": "0000"}
DWARF_FLAME = {"evolstage_flame": 250, "mass_flame": 1.0, "flags_flame": "0000"}
DWARF_ESPHS = {"teff_esphs": 15_000, "logg_esphs": 4.0}
GIANT_ESPHS = {"teff_esphs": 15_000, "logg_esphs": 3.2}
# An ESP-ELS white dwarf at 10 pc with M_G 13, below the white-dwarf line for
# any BP − RP under 2.3.
BLUE = {"phot_bp_mean_mag": 13.0, "phot_rp_mean_mag": 13.0}
WD_TAG = {"spectraltype_espels": "WD", "flags_espels_spectraltype": "1"}
ESP_WHITE_DWARF = WD_TAG | {
    "parallax": 100.0,
    "parallax_error": 1.0,
    "phot_g_mean_mag": 13.0,
}


class TestParseSpectralType:
    """The letter, stage and other families of an MK spectral type."""

    @pytest.mark.parametrize(
        ("text", "letter", "stage"),
        [
            ("G2V", "G", "main-sequence"),
            ("K2III", "K", "giant"),
            ("K0III-IV", "K", "giant"),
            ("G8/K0III", "G", "giant"),
            ("F5 IV-V", "F", "subgiant"),
            ("M1.5Ve", "M", "main-sequence"),
            ("B1Ia+", "B", "hypergiant"),
            ("G0 0-Ia", "G", "hypergiant"),
            ("O9.7Iab", "O", "supergiant"),
            ("K3IIb", "K", "bright-giant"),
            ("M2VI", "M", "subdwarf"),
            ("sdB", "B", "subdwarf"),
            ("sdB2VIIHe3", "B", "subdwarf"),
            ("sdOB", "B", "subdwarf"),
            ("dM3", "M", "main-sequence"),
            ("gK0", "K", "giant"),
            ("kA2hA5mA7V", "A", "main-sequence"),
            ("A0mA1Va", "A", "main-sequence"),
            ("A5mF2 (IV)", "A", "subgiant"),
            ("A3mB9.5IV", "A", "subgiant"),
            ("hF5", "F", None),
            ("K0", "K", None),
            ("DA3.2", "D", None),
            ("DAV4.2", "D", None),
            ("DBV", "D", None),
            ("WC8+O9I", "W", None),
            ("C-N5", "C", None),
            ("C5,4", "C", None),
            ("S3/2", "S", None),
            ("R0", "R", None),
            ("L5", "L", None),
            ("T7.5", "T", None),
            ("K0III+A2V", "K", "giant"),
            ("K5+III", "K", "giant"),
            ("B5+K3III", "B", None),
            ("G2_0", "G", "hypergiant"),
            ("K2_0-Ia", "K", "hypergiant"),
            ("F(6)V", "F", "main-sequence"),
            ("K(2)(III)", "K", "giant"),
            ("B(0/3)ne", "B", None),
            ("ON8.5V", "O", "main-sequence"),
            ("BC0.7Ia", "B", "supergiant"),
        ],
    )
    def test_letter_and_stage(self, text, letter, stage):
        found_letter, found_stage, _ = families.parse_spectral_type(text)
        assert (found_letter, found_stage) == (letter, stage)

    @pytest.mark.parametrize("text", ["O-rich", "CEMP-s", "Ce", "kA5mF0", "?"])
    def test_no_class(self, text):
        assert families.parse_spectral_type(text)[:2] == (None, None)

    @pytest.mark.parametrize(
        ("text", "family"),
        [
            ("PSR", "pulsar"),
            ("LBV", "luminous-blue-variable"),
            ("PG1159", "pg-1159-star"),
            ("K1Ba2", "barium-star"),
            ("G8IIIBa0.3", "barium-star"),
        ],
    )
    def test_other_families(self, text, family):
        assert names(families.parse_spectral_type(text)[2]) == {family}

    @pytest.mark.parametrize("text", ["kA6hF1mF1(IV)Ba", "C5,3e_Ba5"])
    def test_ba_of_an_am_or_carbon_star_is_no_barium_star(self, text):
        assert not families.parse_spectral_type(text)[2].any()

    @pytest.mark.parametrize(
        ("text", "found"),
        [
            ("DAV4.5", {"zz-ceti-variable", "pulsating-white-dwarf", "white-dwarf"}),
            ("DAZV", {"zz-ceti-variable", "pulsating-white-dwarf", "white-dwarf"}),
            ("DABV", {"zz-ceti-variable", "pulsating-white-dwarf", "white-dwarf"}),
            ("DBV3", {"pulsating-white-dwarf", "white-dwarf"}),
            ("DBAV", {"pulsating-white-dwarf", "white-dwarf"}),
            ("DA2", {"white-dwarf"}),
        ],
    )
    def test_a_pulsating_white_dwarf(self, text, found):
        assert set(families.of_spectral_type(text)) - set(rules.ROOTS) == found


class TestPublished:
    """Families from catalogued classifications only, and a paper's log g."""

    def test_a_paper_log_g_of_a_white_dwarf(self):
        published, _ = classify({"logg_literature": 8.0}, {"logg_literature": 4.4})
        assert published[0] == {"white-dwarf"}
        assert published[1] == set()

    def test_spectral_type_with_its_parents(self):
        published, estimated = classify({"simbad_sp_type": "G2V"})
        assert published[0] == {"g-type-main-sequence", "main-sequence", "dwarf"}
        assert estimated[0] == set()

    def test_simbad_type_comes_before_hipparcos(self):
        published, _ = classify({"simbad_sp_type": "K2III", "sp_type": "K2V"})
        assert published[0] == {"giant", "red-giant"}

    def test_the_type_of_the_simbad_system_comes_after_simbad(self):
        system = {"simbad_system_sp_type": "M5Iae", "sp_type": "M3/M4II:"}
        published, _ = classify(system, system | {"simbad_sp_type": "M2V"})
        assert published[0] == {"supergiant", "red-supergiant"}
        assert published[1] == {"red-dwarf", "main-sequence", "dwarf"}

    def test_the_object_type_of_the_simbad_system(self):
        published, _ = classify(
            {"simbad_otype": "LP?", "simbad_system_otype": "s*r", "sp_type": "M3"}
        )
        assert published[0] == {"supergiant", "red-supergiant"}

    def test_a_white_dwarf_type_of_the_system_needs_gaia_to_agree(self):
        red = {"phot_bp_mean_mag": 15.0, "phot_rp_mean_mag": 13.2}
        blue = {"phot_bp_mean_mag": 15.0, "phot_rp_mean_mag": 14.8}
        system = {"simbad_system_sp_type": "DA2.4", "sp_type": "M1V"}
        published, _ = classify(
            system | red | WD_TAG | {"flags_espels_spectraltype": "5"},
            system | red | ESP_WHITE_DWARF,
            system | blue,
            {"simbad_system_otype": "WD*"} | red,
        )
        assert published[0] == {"red-dwarf", "main-sequence", "dwarf"}
        assert published[1] == published[2] == {"white-dwarf"}
        assert published[3] == set()

    def test_with_no_distance_the_tag_alone_keeps_the_systems_white_dwarf(self):
        """The white-dwarf line needs an absolute G, so it cannot rule the tag
        out."""
        red = {"phot_bp_mean_mag": 15.0, "phot_rp_mean_mag": 13.2}
        system = {"simbad_system_sp_type": "DA2.4", "sp_type": "M1V"}
        no_distance = WD_TAG | {"phot_g_mean_mag": 14}
        published, _ = classify(system | red | no_distance)
        assert published[0] == {"white-dwarf"}

    def test_a_white_dwarf_type_of_the_system_drops_only_its_own_column(self):
        red = {"phot_bp_mean_mag": 15.0, "phot_rp_mean_mag": 12.5}
        published, _ = classify(
            {"simbad_system_otype": "WD*", "simbad_system_sp_type": "M4.5V"} | red
        )
        assert published[0] == {"red-dwarf", "main-sequence", "dwarf"}

    @pytest.mark.parametrize(
        ("text", "composite"),
        [
            ("DA2+dM", True),
            ("G8/K0V+(F)", True),
            ("B1.5IV+(B2V)", True),
            ("sdB+?", True),
            ("K5+III", False),
            ("M2+V", False),
            ("B1Ia+", False),
        ],
    )
    def test_a_composite_type(self, text, composite):
        found = rules.COMPOSITE_SPECTRAL_TYPE.search(text) is not None
        assert found == composite

    def test_the_spectral_type_of_a_row(self):
        table = rows(
            {"simbad_system_sp_type": "DA", "sp_type": "M1V"},
            {"simbad_system_sp_type": "M5Iae", "sp_type": "M3/M4II:"},
            {"simbad_system_sp_type": "DA", "sp_type": "M1V"}
            | {"phot_bp_mean_mag": 15.0, "phot_rp_mean_mag": 13.2},
        )
        assert families.spectral_type(table).to_pylist() == ["DA", "M5Iae", "M1V"]

    def test_host_type_is_last(self):
        published, _ = classify({"sp_type": "M4V", "host_spectral_type": "K"})
        assert "red-dwarf" in published[0]
        published, _ = classify({"host_spectral_type": "M4V"})
        assert "red-dwarf" in published[0]

    def test_a_bright_giant_is_a_giant(self):
        published, _ = classify({"sp_type": "K3IIb"}, {"sp_type": "B2II"})
        assert published[0] == {"bright-giant", "red-giant", "giant"}
        assert published[1] == {"bright-giant", "blue-giant", "giant"}

    def test_an_object_type_red_giant_has_the_giant_stage(self):
        published, estimated = classify(
            {
                "simbad_otype": "RG*",
                "spectraltype_espels": "K",
                "flags_espels_spectraltype": "2",
            }
            | DWARF_FLAME
        )
        assert published[0] == {"red-giant", "giant"}
        assert estimated[0] == set()

    def test_a_letter_family_keeps_its_stage_to_its_letter(self):
        published, _ = classify(
            {"simbad_otype": "RG*", "sp_type": "B"},
            {"simbad_otype": "RG*", "sp_type": "K"},
        )
        assert published[0] == {"red-giant", "giant"}
        assert published[1] == {"red-giant", "giant"}

    def test_of_a_spectral_type(self):
        assert families.of_spectral_type("G2V") == [
            "classification",
            "dwarf",
            "g-type-main-sequence",
            "main-sequence",
        ]
        tree = rules.FAMILIES, rules.PARENTS
        assert families.most_specific(families.of_spectral_type("G2V"), *tree) == [
            "g-type-main-sequence"
        ]
        assert families.most_specific(families.of_spectral_type("K3IIb"), *tree) == [
            "bright-giant",
            "red-giant",
        ]

    def test_colour_supergiants(self):
        published, _ = classify(
            {"sp_type": "M2Iab"}, {"sp_type": "B8Ia"}, {"sp_type": "G0Ia+"}
        )
        assert published[0] == {"red-supergiant", "supergiant"}
        assert published[1] == {"blue-supergiant", "supergiant"}
        assert published[2] == {"yellow-hypergiant", "hypergiant"}

    def test_simbad_object_types(self):
        published, _ = classify(
            {"simbad_otype": "Mi*"},
            {"simbad_otype": "Psr"},
            {"simbad_otype": "EB*"},
            {"simbad_otype": "WD?"},
        )
        assert published[0] == {
            "mira-variable",
            "asymptotic-giant-branch",
            "variable-star",
        }
        assert published[1] == {"pulsar", "neutron-star"}
        assert published[2] == {"variable-star"}
        assert published[3] == set()

    def test_candidate_types_are_estimates(self):
        published, estimated = classify(
            {"simbad_otype": "BD?"},
            {"simbad_otype": "WD?"},
            {"simbad_otype": "BD?", "sp_type": "M4V"},
            {"host_simbad_otype": "WD?"},
            {"host_simbad_otype": "WD*"},
        )
        assert published[:2] == [set(), set()]
        assert estimated[0] == {"brown-dwarf", "dwarf"}
        assert estimated[1] == {"white-dwarf"}
        assert "brown-dwarf" not in published[2] | estimated[2]
        assert estimated[3] == {"white-dwarf"}
        # A host's confirmed type counts, also on a node, whose class does not.
        assert published[4] == {"white-dwarf"}

    def test_a_bright_candidate_is_no_brown_dwarf(self):
        star = {"simbad_otype": "BD?", "parallax": 20.0, "parallax_error": 0.1}
        star |= DWARF_FLAME
        _, estimated = classify(
            {**star, "phot_g_mean_mag": 11.0},
            {**star, "phot_g_mean_mag": 17.0},
            {**star, "phot_g_mean_mag": 11.0, "parallax_error": None},
            {**star, "phot_g_mean_mag": 20.5, "parallax": 0.4, "parallax_error": 1.0},
            # OGLE-2012-BLG-0358L: no 5σ parallax, but a catalogue distance.
            {
                "simbad_otype": "BD?",
                "phot_g_mean_mag": 17.76,
                "parallax": -0.15,
                "parallax_error": 0.16,
                "host_distance": 1760.0,
            },
            {**star, "phot_g_mean_mag": 17.0, "parallax": None, "distance": 20.0},
        )
        assert estimated[0] == {"main-sequence", "dwarf"}
        assert "brown-dwarf" in estimated[1]
        assert "brown-dwarf" in estimated[2]
        assert "brown-dwarf" in estimated[3]
        assert "brown-dwarf" not in estimated[4]
        assert "brown-dwarf" in estimated[5]

    def test_a_red_candidate_is_no_white_dwarf(self):
        red = {"phot_bp_mean_mag": 15.0, "phot_rp_mean_mag": 13.2}
        _, estimated = classify(
            {"simbad_otype": "WD?"} | red,
            {"simbad_otype": "WD?"} | red | ESP_WHITE_DWARF,
        )
        assert "white-dwarf" not in estimated[0]
        assert "white-dwarf" in estimated[1]

    def test_an_object_type_stage_joins_the_mk_letter(self):
        published, _ = classify(
            {"simbad_sp_type": "K0", "simbad_otype": "MS*"},
            {"simbad_sp_type": "B1", "simbad_otype": "sg*"},
        )
        assert published[0] == {"k-type-main-sequence", "main-sequence", "dwarf"}
        assert published[1] == {"blue-supergiant", "supergiant"}

    def test_metadata_class(self):
        published, _ = classify({}, classes=["brown dwarf"])
        assert published[0] == {"brown-dwarf", "dwarf"}

    @pytest.mark.parametrize(
        ("star", "families"),
        [
            ({"simbad_otype": "HB*", "simbad_sp_type": "A0V"}, {"horizontal-branch"}),
            ({"simbad_otype": "RG*", "sp_type": "G8IV"}, {"red-giant", "giant"}),
            ({"simbad_otype": "RG*", "sp_type": "G5Ib"}, {"red-giant", "giant"}),
            (
                {"simbad_otype": "TT*", "sp_type": "K3V"},
                {"t-tauri", "pre-main-sequence", "variable-star"},
            ),
            (
                {"simbad_otype": "Ae*", "sp_type": "B9V"},
                {"herbig-ae-be", "pre-main-sequence"},
            ),
            (
                {"simbad_otype": "BD*", "sp_type": "L3V"},
                {"l-dwarf", "brown-dwarf", "dwarf"},
            ),
            (
                {"simbad_otype": "BD*", "sp_type": "L3.V"},
                {"l-dwarf", "brown-dwarf", "dwarf"},
            ),
            ({"simbad_otype": "WR*", "sp_type": "Ofpe/WN9"}, {"wolf-rayet"}),
            ({"simbad_otype": "WR*", "sp_type": "O2If*/WN5"}, {"wolf-rayet"}),
            ({"simbad_otype": "WR*", "sp_type": "O2.5If*/WN6+OB"}, {"wolf-rayet"}),
            ({"simbad_system_otype": "WR*", "sp_type": "O2If*-WN6"}, {"wolf-rayet"}),
        ],
    )
    def test_an_object_type_beats_an_mk_class(self, star, families):
        published, estimated = classify(star)
        assert published[0] == families
        assert estimated[0] == set()

    def test_a_class_beats_an_mk_class_as_its_object_type_does(self):
        published, _ = classify({"sp_type": "L5V"}, classes=["brown dwarf"])
        assert published[0] == {"l-dwarf", "brown-dwarf", "dwarf"}

    @pytest.mark.parametrize(
        ("star", "families"),
        [
            (
                {"simbad_otype": "Y*O", "sp_type": "G8V"},
                {"g-type-main-sequence", "main-sequence", "dwarf"},
            ),
            (
                {"simbad_otype": "Or*", "sp_type": "B2Ve"},
                {"b-type-main-sequence", "main-sequence", "dwarf", "variable-star"},
            ),
            ({"simbad_otype": "TT*", "sp_type": "G5IV"}, {"subgiant", "variable-star"}),
            (
                {"simbad_otype": "Or*", "sp_type": "B1III"},
                {"blue-giant", "giant", "variable-star"},
            ),
            (
                {"simbad_otype": "s*b", "sp_type": "B1II"},
                {"blue-giant", "giant", "bright-giant"},
            ),
        ],
    )
    def test_an_mk_class_beats_an_object_type(self, star, families):
        published, _ = classify(star)
        assert published[0] == families

    @pytest.mark.parametrize(
        ("star", "kept"),
        [
            ({"simbad_otype": "BD*", "sp_type": "M8V"}, {"brown-dwarf", "red-dwarf"}),
            (
                {"simbad_otype": "BD*", "sp_type": "L1V"},
                {"brown-dwarf", "main-sequence"},
            ),
            (
                {"simbad_otype": "Or*", "sp_type": "O5V"},
                {"pre-main-sequence", "main-sequence"},
            ),
            (
                {"simbad_otype": "WR*", "sp_type": "O3If*"},
                {"wolf-rayet", "blue-supergiant"},
            ),
            (
                {"simbad_otype": "WR*", "sp_type": "B0I+WN"},
                {"wolf-rayet", "blue-supergiant"},
            ),
        ],
    )
    def test_too_little_evidence_keeps_both(self, star, kept):
        published, _ = classify(star)
        assert kept <= published[0]

    def test_sources_add_up(self):
        published, _ = classify({"sp_type": "K1III", "simbad_otype": "LP*"})
        assert published[0] == {"giant", "red-giant", "variable-star"}


class TestCatalogued:
    """The GCVS and ATNF types give published families, the SPICY classes
    estimated ones."""

    @pytest.mark.parametrize(
        "vartype", ["UV", "UVN", "BY+UV", "UV+BY:", "UVN(YY)", "INST(YY)+UV"]
    )
    def test_a_gcvs_flare_type(self, vartype):
        published, _ = classify({"vartype_gcvs": vartype})
        assert published[0] == {"flare-star", "variable-star"}

    @pytest.mark.parametrize("vartype", ["UV:", "BY+UV:", "EA", "M", "UVN(YY):"])
    def test_an_uncertain_or_other_gcvs_type_gives_none(self, vartype):
        published, _ = classify({"vartype_gcvs": vartype})
        assert published[0] == set()

    @pytest.mark.parametrize(
        ("cls", "found"),
        [
            ("magnetar", {"magnetar", "neutron-star"}),
            ("binary pulsar", {"binary-pulsar", "pulsar", "neutron-star"}),
            ("pulsar", {"pulsar", "neutron-star"}),
        ],
    )
    def test_a_pulsar_class(self, cls, found):
        published, _ = classify({}, classes=[cls])
        assert published[0] == found

    def test_a_magnetar_stops_the_flame_stage(self):
        published, estimated = classify(DWARF_FLAME, classes=["magnetar"])
        assert published[0] == {"magnetar", "neutron-star"}
        assert estimated[0] == set()

    @pytest.mark.parametrize(
        ("spicy_class", "found"),
        [
            ("ClassI", {"protostar"}),
            ("FS", {"protostar"}),
            ("ClassII", set()),
            ("uncertain", set()),
        ],
    )
    def test_spicy_classes(self, spicy_class, found):
        published, estimated = classify({"class_spicy": spicy_class})
        assert published[0] == set()
        assert estimated[0] == found

    def test_a_spicy_protostar_stops_the_flame_stage(self):
        published, estimated = classify({"class_spicy": "FS"} | DWARF_FLAME)
        assert published[0] == set()
        assert estimated[0] == {"protostar"}

    @pytest.mark.parametrize(
        ("label", "found"),
        [
            ("TTauri", {"t-tauri", "pre-main-sequence"}),
            ("HerbigStar", {"herbig-ae-be", "pre-main-sequence"}),
        ],
    )
    def test_an_esp_els_label_stops_a_spicy_protostar(self, label, found):
        _, estimated = classify({"classlabel_espels": label, "class_spicy": "FS"})
        assert estimated[0] == found

    def test_a_catalogued_stage_stops_a_spicy_protostar(self):
        published, estimated = classify({"sp_type": "K5V", "class_spicy": "ClassI"})
        assert "protostar" not in published[0] | estimated[0]


class TestEstimated:
    """Families that need a Gaia estimate."""

    def test_a_candidate_class_is_an_estimate(self):
        classes = pa.array(["white dwarf"] * 3)
        bases = pa.array(["candidate", "confirmed", None])
        published, estimated = families.masks(rows({}, {}, {}), classes, bases)
        found = [
            ("white-dwarf" in names(p), "white-dwarf" in names(e))
            for p, e in zip(published, estimated, strict=True)
        ]
        assert found == [(False, True), (True, False), (True, False)]

    def test_letter_and_stage_from_gaia(self):
        published, estimated = classify(
            {"spectraltype_espels": "K", "flags_espels_spectraltype": "2"} | DWARF_FLAME
        )
        assert published[0] == set()
        assert estimated[0] == {"k-type-main-sequence", "main-sequence", "dwarf"}

    def test_published_letter_with_an_estimated_stage(self):
        published, estimated = classify(
            {
                "sp_type": "K0",
                "spectraltype_espels": "M",
                "flags_espels_spectraltype": "1",
            }
            | DWARF_FLAME
        )
        assert published[0] == set()
        assert estimated[0] == {"k-type-main-sequence", "main-sequence", "dwarf"}

    def test_a_published_stage_stops_the_estimates(self):
        published, estimated = classify(
            {
                "sp_type": "K2III",
                "spectraltype_espels": "G",
                "flags_espels_spectraltype": "1",
            }
            | DWARF_FLAME
        )
        assert published[0] == {"giant", "red-giant"}
        assert estimated[0] == set()

    def test_a_published_white_dwarf_stops_the_estimates(self):
        _, estimated = classify(
            {
                "simbad_otype": "WD*",
                "spectraltype_espels": "A",
                "flags_espels_spectraltype": "1",
            }
            | DWARF_FLAME
        )
        assert estimated[0] == set()

    def test_a_published_variable_does_not_stop_them(self):
        published, estimated = classify(
            {
                "simbad_otype": "EB*",
                "spectraltype_espels": "G",
                "flags_espels_spectraltype": "3",
            }
            | DWARF_FLAME
        )
        assert published[0] == {"variable-star"}
        assert estimated[0] == {"g-type-main-sequence", "main-sequence", "dwarf"}

    def test_a_tag_set_from_gspphot_does_not_count(self):
        """Quality 7 is not an ESP-ELS class."""
        star = {"spectraltype_espels": "G", "flags_espels_spectraltype": "7"}
        _, estimated = classify(star | DWARF_FLAME)
        assert estimated[0] == {"main-sequence", "dwarf"}

    def test_hot_tags_do_not_count(self):
        """DR4 confuses O tags with B tags, and faint B tags are often cool stars."""
        star = {
            "spectraltype_espels": "B",
            "flags_espels_spectraltype": "1",
        } | DWARF_FLAME
        _, estimated = classify(star | DWARF_ESPHS)
        assert estimated[0] == {"main-sequence", "dwarf"}

    def test_o_and_b_stages_come_from_esphs(self):
        published, estimated = classify(
            {"sp_type": "B5"} | DWARF_FLAME | GIANT_ESPHS,
            {"sp_type": "O7", "teff_esphs": 35_000, "logg_esphs": 4} | DWARF_FLAME,
            {"sp_type": "B5"} | DWARF_FLAME,
            {"sp_type": "A0"} | DWARF_FLAME | GIANT_ESPHS,
            {"sp_type": "B5"} | DWARF_ESPHS,
        )
        assert estimated[0] == {"blue-giant", "giant"}
        assert estimated[1] == {"o-type-main-sequence", "main-sequence", "dwarf"}
        assert estimated[2] == set()
        assert estimated[3] == {"a-type-main-sequence", "main-sequence", "dwarf"}
        assert published[4] == set()
        assert estimated[4] == {"b-type-main-sequence", "main-sequence", "dwarf"}

    def test_esphs_needs_the_temperature_of_the_letter(self):
        _, estimated = classify(
            {"sp_type": "B2", "teff_esphs": 35_000, "logg_esphs": 4.0},
            {"sp_type": "B9", "teff_esphs": 9_000, "logg_esphs": 4.0},
            {"sp_type": "O9", "teff_esphs": 8_000, "logg_esphs": 4.0},
            {"sp_type": "O9", "teff_esphs": 20_000, "logg_esphs": 4.0},
            {"sp_type": "O9", "teff_esphs": 25_000, "logg_esphs": 4.0},
        )
        assert estimated[:4] == [set(), set(), set(), set()]
        assert estimated[4] == {"o-type-main-sequence", "main-sequence", "dwarf"}

    def test_esphs_gives_no_stage_above_the_main_sequence(self):
        _, estimated = classify(
            {"sp_type": "B2", "teff_esphs": 25_000, "logg_esphs": 4.6},
            {"sp_type": "B2", "teff_esphs": 25_000, "logg_esphs": 4.5},
        )
        assert estimated[0] == set()
        assert estimated[1] == {"b-type-main-sequence", "main-sequence", "dwarf"}

    @pytest.mark.parametrize(
        "star",
        [
            {"sp_type": "B2", "classlabel_espels": "beStar"},
            {"sp_type": "B2", "simbad_otype": "Be*"},
            {"sp_type": "B2", "simbad_otype": "Em*"},
            {"sp_type": "B2", "simbad_otype": "Be?"},
            {"simbad_sp_type": "B2", "sp_type": "B2Ve"},
            {"sp_type": "B2e"},
            {"sp_type": "B(0/3)ne"},
            {"sp_type": "B[e]"},
            {"sp_type": "B1:pe+K0"},
        ],
    )
    def test_esphs_gives_an_emission_line_star_no_stage(self, star):
        _, estimated = classify(star | DWARF_ESPHS)
        assert estimated[0] == set()

    @pytest.mark.parametrize(
        ("text", "emission"),
        [
            ("B1IV-Ve", 1),
            ("B1Iae", 1),
            ("O9.5V((f))e", 1),
            ("B2He-weak", 0),
            ("B9pSiFe", 0),
            ("B5pec", 0),
            ("B5+K0e", 0),
            ("B5+IIIe", 1),
            ("B1Ia+e", 1),
            ("B3+Ve", 1),
            ("B2+Vne", 1),
            ("B2Ve+K0III", 1),
        ],
    )
    def test_emission_lines_of_a_type(self, text, emission):
        assert families._emission_lines(text) == (emission,)

    def test_tag_quality(self):
        _, estimated = classify(
            {"spectraltype_espels": "K", "flags_espels_spectraltype": "6"}
            | DWARF_FLAME,
            {"spectraltype_espels": "AGBC", "flags_espels_spectraltype": "5"},
            {"spectraltype_espels": "AGBC", "flags_espels_spectraltype": "0"},
            {"spectraltype_espels": "K", "flags_espels_spectraltype": "5"}
            | DWARF_FLAME,
            {"spectraltype_espels": "K", "flags_espels_spectraltype": "4"}
            | DWARF_FLAME,
            {"spectraltype_espels": "B", "flags_espels_spectraltype": "2"}
            | DWARF_FLAME,
        )
        assert estimated[0] == {"main-sequence", "dwarf"}
        assert estimated[1] == set()
        assert estimated[2] == {"carbon-star"}
        assert estimated[3] == {"main-sequence", "dwarf"}
        assert estimated[4] == {"k-type-main-sequence", "main-sequence", "dwarf"}
        assert estimated[5] == {"main-sequence", "dwarf"}

    def test_the_spectroscopic_flame_run_comes_first(self):
        _, estimated = classify(
            DWARF_FLAME
            | {
                "evolstage_flame_spec": 450,
                "mass_flame_spec": 1.2,
                "flags_flame_spec": "0000",
            }
        )
        assert estimated[0] == {"subgiant"}

    def test_a_flame_stage_needs_a_mass(self):
        _, estimated = classify(
            GIANT_FLAME,
            GIANT_FLAME | {"mass_flame": 3.0},
            {"evolstage_flame": 250, "flags_flame": "0002"},
            GIANT_FLAME | {"evolstage_flame": 490, "mass_flame": 3.0},
        )
        assert estimated[0] == {"giant"}
        assert estimated[1] == {"giant"}
        assert estimated[2] == set()
        assert estimated[3] == {"giant"}

    def test_the_flame_flag_digits_gate_nothing(self):
        """DR4 digit A is the quality of the input data, not a giant mark."""
        _, estimated = classify(
            DWARF_FLAME | {"mass_flame": 3.0, "flags_flame": "1000"},
            GIANT_FLAME | {"flags_flame": "3130"},
        )
        assert estimated[0] == {"main-sequence", "dwarf"}
        assert estimated[1] == {"giant"}

    def test_an_estimated_letter_joins_an_object_type_stage(self):
        published, estimated = classify(
            {
                "simbad_otype": "MS*",
                "spectraltype_espels": "K",
                "flags_espels_spectraltype": "2",
            }
        )
        assert published[0] == {"main-sequence", "dwarf"}
        assert estimated[0] == {"k-type-main-sequence"}

    def test_red_giant_from_letter_and_stage(self):
        _, estimated = classify(
            {"spectraltype_espels": "M", "flags_espels_spectraltype": "2"} | GIANT_FLAME
        )
        assert estimated[0] == {"red-giant", "giant"}

    def test_white_dwarf_from_the_esp_els_tag(self):
        _, estimated = classify(
            ESP_WHITE_DWARF | BLUE | DWARF_FLAME,
            ESP_WHITE_DWARF | BLUE | {"sp_type": "G2V"},
        )
        assert estimated[0] == {"white-dwarf"}
        assert estimated[1] == set()

    def test_a_tagged_white_dwarf_lies_below_the_white_dwarf_line(self):
        """ESP-ELS also tags hot subdwarfs WD."""
        _, estimated = classify(
            ESP_WHITE_DWARF | BLUE,
            ESP_WHITE_DWARF | BLUE | {"phot_g_mean_mag": 4.0},
            WD_TAG | BLUE,
            ESP_WHITE_DWARF | BLUE | {"flags_espels_spectraltype": "5"},
        )
        assert "white-dwarf" in estimated[0]
        assert "white-dwarf" not in estimated[1]
        assert "white-dwarf" not in estimated[2]
        assert "white-dwarf" not in estimated[3]

    def test_emission_line_classes(self):
        published, estimated = classify(
            {"classlabel_espels": "TTauri"} | DWARF_FLAME,
            {"classlabel_espels": "beStar"},
            {"classlabel_espels": "wC", "sp_type": "WC8"},
        )
        assert estimated[0] == {"t-tauri", "pre-main-sequence"}
        assert estimated[1] == set()
        assert published[2] == {"wolf-rayet"}
        assert estimated[2] == set()

    def test_published_and_estimated_are_apart(self):
        published, estimated = classify(
            {"simbad_otype": "BY*", "sp_type": "K"} | DWARF_FLAME
        )
        assert published[0] == {"variable-star"}
        assert not published[0] & estimated[0]


class TestRoot:
    """The roots of the two trees."""

    def test_every_family_is_below_one_root(self):
        roots = {root: families.BIT[root] for root in rules.ROOTS}
        for family in rules.FAMILIES:
            closed = families._closed(family)
            below = [root for root, bit in roots.items() if (closed & bit).any()]
            assert len(below) == 1, family
            assert family in rules.TREES[below[0]]

    def test_white_dwarfs_and_neutron_stars_are_compact_objects_only(self):
        for family in ("white-dwarf", "neutron-star"):
            closed = families._closed(family)
            assert (closed & families.BIT[rules.COMPACT_ROOT]).any()
            assert not (closed & families.BIT["dwarf"]).any()

    def test_a_star_with_a_family_is_in_the_root(self):
        root = families.BIT[rules.ROOT_FAMILY]
        published, estimated = families.masks(
            rows(
                {"sp_type": "G2V"},
                {"sp_type": "G2V"} | GIANT_FLAME,
                GIANT_FLAME,
                {},
            ),
            pa.array(["star"] * 4, pa.string()),
        )
        assert families.has(published, root).tolist() == [True, True, False, False]
        assert families.has(estimated, root).tolist() == [False, False, True, False]


class TestMasks:
    """Words, bits and counts."""

    def test_bit_n_of_word_w_is_family_n_of_tree_w(self):
        for word, tree in enumerate(rules.TREES.values()):
            for n in (0, 5):
                bit = families.BIT[tree[n]]
                assert bit[word] == 1 << n
                assert bit.sum() == bit[word]

    def test_each_tree_fits_a_word(self):
        assert all(len(tree) <= 64 for tree in rules.TREES.values())

    def test_counts(self):
        bit = families.BIT
        masks = np.stack(
            [
                bit["dwarf"] | bit["giant"] | bit["pulsar"],
                bit["dwarf"],
                families.NONE,
            ]
        )
        counts = families.counts(masks)
        assert counts[rules.FAMILIES.index("dwarf")] == 2
        assert counts[rules.FAMILIES.index("giant")] == 1
        assert counts[rules.FAMILIES.index("pulsar")] == 1
        assert counts.sum() == 4

    def test_the_columns_round_trip(self):
        published = np.stack([families.BIT["giant"], families.BIT["pulsar"]])
        estimated = np.stack([families.NONE, families.BIT["white-dwarf"]])
        found = families.columns(published, estimated)
        assert len(found) == len(families.MASK_FIELDS)
        back = families.from_columns(found)
        assert (back[0] == published).all() and (back[1] == estimated).all()

    def test_every_rule_names_a_family(self):
        tables = (
            rules.LETTER_STAGE_FAMILIES,
            rules.LETTER_FAMILIES,
            rules.SPECTRAL_TYPE_WORDS,
            rules.OTYPE_FAMILIES,
            rules.CANDIDATE_OTYPE_FAMILIES,
            rules.CLASS_FAMILIES,
            rules.ELS_FAMILIES,
            rules.GCVS_FAMILIES,
            rules.SPICY_FAMILIES,
            rules.PARENTS,
            rules.PULSAR_FLAGS,
            rules.ATNF_TYPES,
            rules.X_RAY_BINARY_KINDS,
            rules.X_RAY_DONOR_CLASSES,
            rules.PULSATING_WHITE_DWARF_CLASSES,
        )
        named = {f for table in tables for value in table.values() for f in value}
        named |= set(rules.STATES) | set(rules.PARENTS)
        named |= set(rules.LUMINOSITY_CLASSES.values())
        assert named <= set(rules.FAMILIES)

    def test_every_conflict_rule_names_a_type_letter_and_stage(self):
        conflicts = (*rules.OTYPE_OVER_MK, *rules.MK_OVER_OTYPE)
        codes = {code for code, _, _ in conflicts} | {rules.WN_STAR_OTYPE}
        assert codes <= set(rules.OTYPE_FAMILIES)
        assert set(rules.CLASS_OTYPES.values()) <= set(rules.OTYPE_FAMILIES)
        letters = {
            letter.rstrip("0123456789.")
            for _, given, _ in conflicts
            for letter in given or ()
        }
        letters |= rules.WN_STAR_LETTERS
        assert letters <= set(families.LETTER_CODE)
        stages = {stage for _, _, given in conflicts for stage in given}
        assert stages <= set(families.STAGE_CODE)


def table_names(slug: str, **columns) -> tuple[list[set[str]], list[set[str]]]:
    """The published and estimated families of rows of a table of
    `families.TABLE_RULES`, its columns null but for `columns`."""
    n = len(next(iter(columns.values())))
    table = {t.slug: t for t in (PULSAR_TIMING, X_RAY_BINARY, WHITE_DWARF_FIT)}[slug]
    found = pa.table(
        {
            name: pa.array(columns.get(name, [None] * n), table.schema.field(name).type)
            for name in families.TABLE_RULES[slug][0]
        }
    )
    published, estimated = families.of_rows(slug, found)
    return [names(m) for m in published], [names(m) for m in estimated]


class TestCompactObjects:
    """The compact-object families: from the Metadata class, and from the
    rows of the Pulsar timing, X-ray binary and White-dwarf fit tables."""

    def test_a_black_hole(self):
        """A candidate is in the same family as a confirmed black hole: no
        `class_basis` reaches the masks of a held star."""
        published, estimated = families.masks(
            rows({}, {}), pa.array(["black hole", "star"], pa.string())
        )
        assert names(published[0]) == {"black-hole", "stellar-black-hole"}
        assert (published[0] & families.BIT[rules.COMPACT_ROOT]).any()
        assert not (published[0] & families.BIT[rules.ROOT_FAMILY]).any()
        assert names(published[1]) == set()
        assert not estimated.any()

    def test_a_held_neutron_star(self):
        published, _ = families.masks(rows({}), pa.array(["neutron star"]))
        assert names(published[0]) == {"neutron-star"}

    def test_a_pulsar_timing_row(self):
        published, estimated = table_names(
            PULSAR_TIMING.slug,
            radio=[True, False, None],
            gamma_ray=[False, True, None],
            x_ray=[None, True, None],
            period=[0.0029, 0.030, None],
            binary_model=["ELL1", None, None],
            type_atnf=["RRAT[zhx+23],HE", "NRAD", None],
            soft_gamma_repeater=[None, False, True],
        )
        pulsar = {"pulsar", "neutron-star"}
        assert published == [
            pulsar
            | {
                "radio-pulsar",
                "millisecond-pulsar",
                "binary-pulsar",
                "rotating-radio-transient",
            },
            pulsar | {"gamma-ray-pulsar", "x-ray-pulsar"},
            {"soft-gamma-repeater", "magnetar", "neutron-star"},
        ]
        assert estimated == [set()] * 3

    def test_an_x_ray_binary_row(self):
        published, estimated = table_names(
            X_RAY_BINARY.slug,
            kind=["low-mass", "low-mass", "high-mass", None],
            donor_class=[None, None, "Be?/SFXT", None],
            donor_spectral_type=["WD", "M2 III", "M2 III", None],
            spin_period=[0.003, None, 120.0, None],
            compact_type=["neutron star", "black hole", "neutron star", None],
            variability=[None, "transient", None, None],
            bursts=[True, False, None, None],
        )
        low, high = "low-mass-x-ray-binary", "high-mass-x-ray-binary"
        assert published == [
            {
                "x-ray-binary",
                low,
                "x-ray-burster",
                "ultracompact-x-ray-binary",
                "accreting-millisecond-x-ray-pulsar",
            },
            {"x-ray-binary", low, "symbiotic-x-ray-binary", "soft-x-ray-transient"},
            {
                "x-ray-binary",
                high,
                "supergiant-fast-x-ray-transient",
            },
            {"x-ray-binary"},
        ]
        assert estimated == [set(), set(), {"be-x-ray-binary"}, set()]

    def test_the_held_neutron_star_of_an_x_ray_binary(self):
        rows = pa.table({"spin_period": pa.array([120.0, None], pa.float64())})
        found = [names(m) for m in families.of_held_neutron_stars(rows)]
        assert found == [{"x-ray-pulsar", "pulsar", "neutron-star"}, set()]

    def test_a_published_class_stops_its_estimate(self):
        published, estimated = table_names(
            X_RAY_BINARY.slug, kind=["high-mass"], donor_class=["Be/Be?"]
        )
        assert "be-x-ray-binary" in published[0]
        assert estimated == [set()]

    def test_a_white_dwarf_fit_row(self):
        published, estimated = table_names(
            WHITE_DWARF_FIT.slug,
            spectral_class=["PG1159", "DA", "DAV", None],
            spectral_class_source=[
                "gentile-fusillo-2021",
                "obrien-2024",
                VINCENT_2024,
                None,
            ],
        )
        assert published == [{"pg-1159-star", "white-dwarf"}, set(), set(), set()]
        assert estimated == [
            set(),
            set(),
            {"zz-ceti-variable", "pulsating-white-dwarf", "white-dwarf"},
            set(),
        ]

    @pytest.mark.parametrize(
        ("vartype", "found"),
        [
            ("ZZA", {"zz-ceti-variable", "pulsating-white-dwarf", "white-dwarf"}),
            ("NL+ZZ", {"pulsating-white-dwarf", "white-dwarf"}),
            ("ZZO", {"pulsating-white-dwarf", "white-dwarf"}),
            ("ZZ:", set()),
        ],
    )
    def test_a_gcvs_pulsating_white_dwarf(self, vartype, found):
        published, _ = classify({"vartype_gcvs": vartype})
        assert published[0] == found

    def test_the_kinds_are_those_of_the_x_ray_binary_table(self):
        assert set(rules.X_RAY_BINARY_KINDS) == set(xray_binaries.KIND.values())
