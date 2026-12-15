"""Tests for the accretion disk of the black hole of an X-ray binary: the
Roche geometry, the model light and the rules of the record."""

import math

import numpy as np
import pytest

from space_map_data.constants.planets.families import SOLAR_RADIUS_KM, SUN_TEFF
from space_map_data.constants.stars.families import SUN_ABSOLUTE_G
from space_map_data.constants.stars.literature import Reference
from space_map_data.export.extrasolar import citations, disks

A0620_PERIOD = 7.752336 / 24
# The Schwarzschild radius of 5.86 M☉, km.
A0620_RS = 5.86 * disks.RS_KM


def binary(**values) -> dict:
    """An X-ray binary row: a transient like A0620-00, with no light."""
    return (
        dict.fromkeys(disks.COLUMNS)
        | {
            "kind": "low-mass",
            "variability": "transient",
            "orbital_period": A0620_PERIOD,
            "donor_mass": 0.34,
        }
        | values
    )


def found(distance: float | None = 1060.0, mass: float | None = 5.86, **values) -> dict:
    record = disks.disk(binary(**values), mass, distance)
    assert isinstance(record, dict)
    return record


class TestGeometry:
    """The Roche lobe and the inner Lagrangian point."""

    def test_the_lobe_of_equal_masses(self):
        assert disks.roche_lobe(1.0) == pytest.approx(0.49 / (0.6 + math.log(2)))

    def test_l1_is_halfway_between_equal_masses(self):
        assert disks.l1_distance(1.0, 1.0) == pytest.approx(0.5)

    @pytest.mark.parametrize("companion", [0.05, 0.5, 3.0])
    def test_the_forces_balance_at_l1(self, companion):
        x = disks.l1_distance(1.0, companion)
        total = 1.0 + companion
        pull = -1 / x**2 + companion / (1 - x) ** 2 + total * x - companion
        assert pull == pytest.approx(0.0, abs=1e-9)

    def test_l1_is_farther_from_the_heavier_star(self):
        assert disks.l1_distance(10.0, 1.0) > 0.5 > disks.l1_distance(1.0, 10.0)


class TestModelLight:
    """The light of a model disk, against the Sun's disc."""

    def test_a_disk_like_the_suns_disc(self):
        """One face of the Sun's area at the Sun's temperature, face on."""
        seen = disks.model_magnitude(
            1e-3, SOLAR_RADIUS_KM, lambda r: np.full(r.shape, SUN_TEFF), 0.0
        )
        assert seen == pytest.approx(SUN_ABSOLUTE_G, abs=1e-6)

    def test_an_edge_on_disk_keeps_a_tenth_of_its_face(self):
        def sun(r):
            return np.full(r.shape, SUN_TEFF)

        face_on = disks.model_magnitude(1.0, 1e6, sun, 0.0)
        assert disks.model_magnitude(1.0, 1e6, sun, 90.0) == pytest.approx(
            face_on + 2.5
        )

    def test_a_thin_disk_radiates_its_luminosity(self):
        """Both faces, from the innermost stable orbit outwards."""
        rs, luminosity = 30.0, 1e38
        kelvin = disks.thin_disk(luminosity, rs)
        edges = np.geomspace(3 * rs, 3e7 * rs, 20_001)
        middles = np.sqrt(edges[1:] * edges[:-1])
        area = math.pi * np.diff((edges * disks.METRES_PER_KM) ** 2)
        watts = 2 * np.sum(disks.STEFAN_BOLTZMANN * kelvin(middles) ** 4 * area)
        assert watts / disks.WATTS_PER_ERG_S == pytest.approx(luminosity, rel=1e-3)


class TestState:
    """A transient is quiescent and a persistent source bright, each with
    its edges."""

    def test_a_quiescent_disk(self):
        record = found()
        assert record["state"] == "quiescent"
        assert record["inner_radius"] == pytest.approx(1e3 * A0620_RS)
        # About half of the separation of 2.6 million km.
        assert record["outer_radius"] == pytest.approx(1.25e6, rel=0.01)
        assert "inner_radius" in record["assumed"]
        assert "outer_radius" not in record["assumed"]

    def test_a_bright_disk(self):
        record = found(variability="persistent", mean_luminosity=1e37)
        assert record["state"] == "bright"
        assert record["inner_radius"] == pytest.approx(3 * A0620_RS)
        separation = record["outer_radius"] / 0.9 / disks.roche_lobe(5.86 / 0.34)
        assert separation == pytest.approx(2.53e6, rel=0.01)
        assert "inner_radius" not in record["assumed"]

    def test_no_variability_is_quiescent_and_assumed(self):
        record = found(variability=None)
        assert record["state"] == "quiescent" and "state" in record["assumed"]

    def test_a_wind_fed_disk_has_an_assumed_size(self):
        record = found(
            kind="high-mass",
            variability="persistent",
            donor_mass=40.6,
            mean_luminosity=2e37,
        )
        assert "outer_radius" in record["assumed"]

    def test_a_binary_of_no_kind_has_an_assumed_size(self):
        """WATCHDOG and BlackCAT do not say how the disk is fed."""
        assert "outer_radius" in found(kind=None)["assumed"]
        assert "outer_radius" not in found()["assumed"]


class TestMissingInputs:
    """A hole with no mass or no period has no disk; a low-mass donor with no
    mass is the main-sequence star that fills its lobe."""

    @pytest.mark.parametrize("mass", [None, 0.0, -1.0])
    def test_no_mass(self, mass):
        assert disks.disk(binary(), mass, 1060.0) == disks.NoDisk.MASS

    @pytest.mark.parametrize("period", [None, 0.0])
    def test_no_period(self, period):
        row = binary(orbital_period=period)
        assert disks.disk(row, 5.86, 1060.0) == disks.NoDisk.PERIOD

    def test_a_donor_mass_of_zero_is_none(self):
        assert found(donor_mass=0.0) == found(donor_mass=None)

    @pytest.mark.parametrize("flag", ["orbital_period_assumed", "donor_mass_assumed"])
    def test_a_value_assumed_in_a_model(self, flag):
        assert "outer_radius" not in found(**{flag: False})["assumed"]
        assert "outer_radius" in found(**{flag: True})["assumed"]

    def test_the_middle_of_a_mass_range(self):
        record = disks.disk(binary(inclination=51.0), 5.86, 1060.0, True)
        assert isinstance(record, dict)
        assert record["assumed"] == [
            "inner_radius",
            "outer_radius",
            "position_angle",
            "abs_mag",
        ]

    def test_a_low_mass_donor_with_no_mass(self):
        record = found(donor_mass=None)
        with_donor = found(donor_mass=0.11 * 7.752336)
        assert record["outer_radius"] == pytest.approx(with_donor["outer_radius"])
        assert "outer_radius" in record["assumed"]

    def test_the_donor_of_a_long_period_is_at_most_a_solar_mass(self):
        long = {"orbital_period": 4.0}
        record = found(donor_mass=None, **long)
        assert record["outer_radius"] == pytest.approx(
            found(donor_mass=1.0, **long)["outer_radius"]
        )

    @pytest.mark.parametrize("kind", ["high-mass", None])
    def test_another_donor_with_no_mass(self, kind):
        row = binary(kind=kind, donor_mass=None)
        assert disks.disk(row, 5.86, 1060.0) == disks.NoDisk.DONOR

    def test_a_bright_disk_with_no_light(self):
        row = binary(variability="persistent")
        assert disks.disk(row, 5.86, 1060.0) == disks.NoDisk.LIGHT

    def test_a_truncated_disk_wider_than_its_lobe(self):
        row = binary(orbital_period=0.1 / 24)
        assert disks.disk(row, 60.0, 1060.0) == disks.NoDisk.WIDTH


class TestInclination:
    """The row's inclination, the middle of a range, else 60°."""

    def test_a_value(self):
        record = found(inclination=51.0, inclination_source="watchdog")
        assert (record["inclination"], record["inclination_source"]) == (
            51.0,
            "watchdog",
        )
        assert "inclination" not in record["assumed"]
        assert record["references"] == []

    def test_a_papers_value_is_cited(self):
        record = found(
            inclination=67.0,
            inclination_source="literature",
            inclination_reference="khargharia_2010",
        )
        (cited,) = record["references"]
        assert cited["short"] == "Khargharia et al. 2010"

    def test_the_middle_of_a_range(self):
        record = found(
            inclination_lower=54.0,
            inclination_upper=65.0,
            inclination_source="watchdog",
        )
        assert record["inclination"] == 59.5
        assert "inclination" not in record["assumed"]

    def test_none(self):
        record = found()
        assert record["inclination"] == 60.0 and "inclination" in record["assumed"]
        assert record["inclination_source"] is None

    @pytest.mark.parametrize(
        ("bounds", "expected"),
        [
            ({"inclination_lower": 47.0}, 60.0),
            ({"inclination_lower": 75.0}, 75.0),
            ({"inclination_upper": 40.0}, 40.0),
        ],
    )
    def test_a_limit_holds_the_assumed_value(self, bounds, expected):
        record = found(inclination_source="blackcat", **bounds)
        assert record["inclination"] == expected
        assert "inclination" in record["assumed"]
        assert record["inclination_source"] is None


QUIESCENT_R: dict = {"quiescent_mag": 17.12, "quiescent_band": "R", "reddening": 0.35}


class TestMagnitude:
    """BlackCAT's magnitude of the state, else a model."""

    def test_a_quiescent_magnitude_is_a_share_of_the_light(self):
        record = found(**QUIESCENT_R)
        whole = 17.12 - 2.673 * 0.35 - 5 * math.log10(106.0)
        assert record["abs_mag"] == pytest.approx(whole - 2.5 * math.log10(0.4))
        # The catalogue's magnitude is the binary's, not the disk's.
        assert record["abs_mag_source"] == "blackcat-system"
        assert "abs_mag" in record["assumed"]

    def test_the_middle_of_a_range_of_reddening(self):
        ranged = QUIESCENT_R | {
            "reddening": None,
            "reddening_lower": 0.3,
            "reddening_upper": 0.4,
        }
        assert found(**ranged) == found(**QUIESCENT_R)

    def test_a_primed_band_is_its_sdss_band(self):
        plain: dict = QUIESCENT_R | {"quiescent_band": "r"}
        primed: dict = QUIESCENT_R | {"quiescent_band": "r'"}
        assert found(**primed) == found(**plain)

    def test_a_bright_magnitude_is_the_disks(self):
        light: dict = {"outburst_mag": 11.12, "outburst_band": "V", "reddening": 0.35}
        record = found(variability="persistent", **light)
        assert record["abs_mag"] == pytest.approx(
            11.12 - 3.315 * 0.35 - 5 * math.log10(106.0)
        )
        assert record["abs_mag_source"] == "blackcat"
        assert "abs_mag" not in record["assumed"]

    def test_a_magnitude_with_no_reddening_keeps_its_dust(self):
        light: dict = {"outburst_mag": 11.12, "outburst_band": "V"}
        record = found(variability="persistent", **light)
        assert record["abs_mag"] == pytest.approx(11.12 - 5 * math.log10(106.0))
        assert "abs_mag" in record["assumed"]

    def test_the_other_states_magnitude_is_not_read(self):
        record = found(outburst_mag=11.12, outburst_band="V")
        assert record["abs_mag_source"] is None

    @pytest.mark.parametrize(
        "without",
        [
            {"quiescent_band": "Ks"},
            {"distance": None},
            {"distance": 0.0},
            # The light of a hot donor: brighter than the disk at 6,000 K.
            {"quiescent_mag": 10.0},
            # Fainter than the disk at 3,000 K.
            {"quiescent_mag": 21.0},
            # A limit on E(B−V) gives no dust to take off.
            {"reddening": None, "reddening_lower": 6.45},
        ],
    )
    def test_a_quiescent_disk_with_no_optical_light_is_cold(self, without):
        record = found(**QUIESCENT_R | without)
        expected = disks.model_magnitude(
            record["inner_radius"],
            record["outer_radius"],
            lambda r: np.full(r.shape, disks.QUIESCENT_KELVIN),
            60.0,
        )
        assert record["abs_mag"] == pytest.approx(expected)
        assert record["abs_mag_source"] is None
        assert "abs_mag" in record["assumed"]

    @pytest.mark.parametrize(
        "donor",
        [
            # IL Lup, the donor of 4U 1543-47.
            "A2V",
            # V404 Cyg.
            "K0 IV",
            "K-M III",
            "KV-IV",
            "B; GK",
        ],
    )
    def test_a_hot_or_evolved_donor_gives_no_catalogue_magnitude(self, donor):
        quiescent = found(donor_spectral_type=donor, **QUIESCENT_R)
        assert quiescent["abs_mag_source"] is None
        light: dict = {"outburst_mag": 11.12, "outburst_band": "V"}
        bright = found(
            donor_spectral_type=donor,
            variability="persistent",
            mean_luminosity=2e37,
            **light,
        )
        assert bright["abs_mag_source"] == "watchdog"

    @pytest.mark.parametrize("donor", ["K4-5V", "M0V-K6V", "M2 V", "K", None, "WN4"])
    def test_a_cool_dwarf_or_an_unread_type_keeps_it(self, donor):
        record = found(donor_spectral_type=donor, **QUIESCENT_R)
        assert record["abs_mag_source"] == "blackcat-system"

    def test_a_bright_disk_with_a_luminosity(self):
        record = found(variability="persistent", mean_luminosity=2e37)
        expected = disks.model_magnitude(
            record["inner_radius"],
            record["outer_radius"],
            disks.thin_disk(2e37, A0620_RS),
            60.0,
        )
        assert record["abs_mag"] == pytest.approx(expected)
        assert record["abs_mag_source"] == "watchdog"
        assert "abs_mag" in record["assumed"]
        dimmer = found(variability="persistent", mean_luminosity=2e36)
        assert dimmer["abs_mag"] > record["abs_mag"]


class TestPositionAngle:
    """No catalogue gives the axis: the node is null and assumed, unless a
    paper measures the axis."""

    def test_none(self):
        record = found()
        assert record["position_angle"] is None
        assert record["position_angle_source"] is None
        assert "position_angle" in record["assumed"]
        assert record["references"] == []

    @staticmethod
    def of_paper(monkeypatch, kind: str) -> dict:
        paper = Reference("Doe 2020", "A disk (ApJ 1, 1)", "https://doi.org/x")
        monkeypatch.setitem(citations.PAPERS, "doe_2020", paper)
        return found(
            disk_axis=25.0,
            disk_axis_error=1.5,
            disk_axis_kind=kind,
            disk_axis_references=["doe_2020"],
        )

    def test_the_node_is_a_quarter_turn_before_the_axis(self, monkeypatch):
        record = self.of_paper(monkeypatch, "orbit")
        assert record["position_angle"] == 295.0
        assert record["position_angle_error"] == 1.5
        # The axis of the renderer's disk on the sky: north −sin, east cos.
        node = math.radians(record["position_angle"])
        axis = math.degrees(math.atan2(math.cos(node), -math.sin(node)))
        assert axis == pytest.approx(25.0)

    def test_the_axis_of_the_orbit_is_measured(self, monkeypatch):
        record = self.of_paper(monkeypatch, "orbit")
        assert record["position_angle_source"] == "orbit"
        assert "position_angle" not in record["assumed"]
        (cited,) = record["references"]
        assert (cited["source"], cited["short"]) == ("literature", "Doe 2020")

    def test_a_jet_is_assumed_to_be_the_axis(self, monkeypatch):
        record = self.of_paper(monkeypatch, "jet")
        assert record["position_angle"] == 295.0
        assert record["position_angle_source"] == "jet"
        assert "position_angle" in record["assumed"]
        assert [cited["reference"] for cited in record["references"]] == ["doe_2020"]

    def test_the_assumed_fields_are_in_record_order(self):
        record = found(variability=None, donor_mass=None)
        assert record["assumed"] == [
            "state",
            "inner_radius",
            "outer_radius",
            "inclination",
            "position_angle",
            "abs_mag",
        ]
