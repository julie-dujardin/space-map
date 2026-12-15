"""Each orbit source's orbit as the secondary's about the primary, tested on
α Cen AB, Kepler-16 and the eclipses of Kepler-34 and -35."""

import math

import pyarrow as pa
import pyarrow.compute as pc
import pytest

from space_map_data.constants.stars import binaries
from space_map_data.extrasolar.pulsars.atnf import Pulsar
from space_map_data.extrasolar.systems import elements, orbits
from tests.download.orbit_catalogue_files import MSC_LINES
from tests.extrasolar.systems_fakes import (
    KEPLER_16,
    KEPLER_16_GAIA,
    catalogue_orbits,
    msc_orbit_rows,
)

# Rows of the MSC's orb.tsv, as published. 00042-5055 Ab,Ac has velocities
# and the inclination of its eclipses; 16555-0820 Ba,Bb is a copy of ORB6.
# Neither has an angular a.
MSC_ECLIPSING = "00042-5055|Ab,Ac   |      0.5703|58354.2542| 0.001|  0.0000|  0.00|140.00| 87.96|135.10|172.85|    0.00| |d|2024A&A...686A..27R           "
# 07346+3153 Ba,Bb has velocities and a node, and no a.
MSC_COMBINED = "07346+3153|Ba,Bb   |      2.9284|56705.4940| 0.000|  0.0000|106.47|  0.00|110.55| 32.09|  0.00|    0.00| |d|2022ApJ...941....8T           "
MSC_VB6 = "16555-0820|Ba,Bb   |      0.0081| 1998.2874| 0.021|  0.0000|  0.00|150.00|164.18|  0.00|  0.00|    0.00| |y|VB6_Sgr2000 Gl_644Ba,B Gr.8   "
RR_CAE = "gaia/dr3/4788741548375134336"


def _angle(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _kepler(mean: float, e: float) -> float:
    """The true anomaly in degrees at a mean anomaly in degrees."""
    m = math.radians(mean)
    anomaly = m
    for _ in range(50):
        anomaly -= (anomaly - e * math.sin(anomaly) - m) / (1 - e * math.cos(anomaly))
    nu = 2 * math.atan2(
        math.sqrt(1 + e) * math.sin(anomaly / 2),
        math.sqrt(1 - e) * math.cos(anomaly / 2),
    )
    return math.degrees(nu) % 360


def _known(value: float | None) -> float:
    assert value is not None
    return value


def _elements(table: pa.Table) -> list[elements.Elements]:
    found = [elements.catalogue_elements(row) for row in table.to_pylist()]
    return [item for item in found if item is not None]


class TestConventions:
    """Each source's orbit as the secondary's about the primary."""

    def test_alpha_cen_has_one_omega_in_every_source(self, tmp_path):
        """ORB6 and the visual MSC orbit give the secondary's ω, SB9 and SBX
        the primary's."""
        table = catalogue_orbits(tmp_path)
        rows = table.filter(pc.equal(table["system"], "14396-6050"))
        found = {
            (item.source, *item.references): item
            for item in _elements(rows)
            if _known(item.period) < 40_000
        }
        omegas = [_known(item.arg_periastron) for item in found.values()]
        assert len(omegas) == 4
        assert all(_angle(omega, 232.0) < 1.0 for omega in omegas)
        visual = found[("msc", "VB6_Pbx2016 RHD_1AB Gr.2")]
        assert (visual.node, visual.arg_periastron) == (204.75, 232.30)
        assert not visual.omega_fixed and not visual.node_ascending
        spectroscopic = found[("msc", "SB9_815 2002A&A...386..280P")]
        assert spectroscopic.arg_periastron == pytest.approx(51.65 + 180)
        assert spectroscopic.omega_fixed
        assert (spectroscopic.k1, spectroscopic.k2) == (4.61, 5.45)

    def test_kepler_16_paper_and_gaia_agree(self):
        literature, _ = orbits.read_literature()
        row = next(
            r for r in literature.to_pylist() if r["system"] == "/".join(KEPLER_16)
        )
        paper = elements.catalogue_elements(row)
        gaia = elements.gaia_elements(KEPLER_16_GAIA, 0)
        assert paper is not None and gaia is not None
        # Doyle et al.'s ω is the primary's.
        assert paper.arg_periastron == pytest.approx(263.464 - 180)
        assert paper.phase == elements.OSCULATING
        assert paper.mean_anomaly == pytest.approx((92.352 - 263.464) % 360)
        assert gaia.arg_periastron is not None and gaia.node is not None
        assert _angle(_known(paper.arg_periastron), gaia.arg_periastron) < 3
        assert gaia.node == pytest.approx(8.2, abs=0.1) and gaia.node_ascending
        assert gaia.inclination == pytest.approx(85.8, abs=0.1)
        assert gaia.a_au == pytest.approx(paper.a_au, rel=0.02)

    @pytest.mark.parametrize("name", ["Kepler-16", "Kepler-34", "Kepler-35"])
    def test_the_secondary_is_in_front_at_the_primary_eclipse(self, name):
        """The epoch of Kepler-16's fit and the eclipses of Kepler-34 and -35
        put the secondary in front of the primary, at ω + ν = 270°."""
        literature, _ = orbits.read_literature()
        keys = {
            "Kepler-16": KEPLER_16,
            "Kepler-34": ("gaia", "dr3", "2079692678777827712"),
            "Kepler-35": ("gaia", "dr3", "2128155371757730816"),
        }
        row = next(
            r for r in literature.to_pylist() if r["system"] == "/".join(keys[name])
        )
        item = elements.catalogue_elements(row)
        assert item is not None and item.mean_anomaly is not None
        eclipse = binaries.BINARIES[keys[name]].epoch
        when = eclipse.value if eclipse else row["osculating_epoch"]
        epoch, period = _known(item.epoch), _known(item.period)
        mean = item.mean_anomaly + 360 * (when - epoch) / period
        nu = _kepler(mean % 360, _known(item.eccentricity))
        assert _angle(_known(item.arg_periastron) + nu, 270.0) < 0.5

    def test_an_msc_orbit_with_no_angular_a_gives_the_primarys_omega(self, tmp_path):
        """An inclination does not make it a visual orbit."""
        (item,) = _elements(msc_orbit_rows(tmp_path, MSC_ECLIPSING))
        assert item.inclination == 87.96
        assert item.arg_periastron == pytest.approx(140.0 + 180)
        assert item.omega_fixed

    def test_velocities_tell_the_ascending_node_with_no_a(self, tmp_path):
        (item,) = _elements(msc_orbit_rows(tmp_path, MSC_COMBINED))
        assert (item.node, item.node_ascending) == (106.47, True)

    def test_proxima_has_a_visual_orbit_whose_a_is_too_large_to_print(self, tmp_path):
        (item,) = _elements(
            msc_orbit_rows(
                tmp_path, next(line for line in MSC_LINES if "|AB,C" in line)
            )
        )
        assert item.arg_periastron == 70.0 and not item.omega_fixed

    def test_a_copy_of_orb6_with_no_a_is_a_visual_orbit(self, tmp_path):
        (item,) = _elements(msc_orbit_rows(tmp_path, MSC_VB6))
        assert item.arg_periastron == 150.0 and not item.omega_fixed

    def test_an_assumed_omega_is_not_fixed(self):
        """RR Cae: Maxted et al. 2007 give e = 0 and no ω."""
        literature, _ = orbits.read_literature()
        row = next(r for r in literature.to_pylist() if r["system"] == RR_CAE)
        item = elements.catalogue_elements(row)
        assert item is not None and "arg_periastron" in item.assumed
        assert item.arg_periastron == elements.CIRCULAR_OMEGA
        assert not item.omega_fixed

    def test_a_secondary_omega_of_a_paper_stays(self):
        literature, _ = orbits.read_literature()
        row = next(
            r
            for r in literature.to_pylist()
            if r["arg_periastron_of"] == binaries.SECONDARY
        )
        item = elements.catalogue_elements(row)
        assert item is not None and item.arg_periastron == row["arg_periastron"]

    def test_a_photocentre_needs_the_flux_ratio(self):
        orbit = KEPLER_16_GAIA | {"nss_solution_type": "Orbital"}
        without = elements.gaia_elements(orbit | {"fluxratio": None}, 0)
        assert without is not None
        assert without.arg_periastron is None and without.a_au is None
        assert without.inclination is not None and without.node is not None
        assert not without.node_ascending
        with_flux = elements.gaia_elements(orbit, 0)
        assert with_flux is not None and with_flux.a_au is not None
        gaia = KEPLER_16_GAIA
        a0, omega = gaia["semi_major_axis"], gaia["arg_periastron"]
        share = gaia["m2"] / (gaia["m1"] + gaia["m2"])
        light = gaia["fluxratio"] / (1 + gaia["fluxratio"])
        assert with_flux.a_au == pytest.approx(a0 / (share - light) / 13.19352913)
        assert with_flux.arg_periastron == pytest.approx((omega + 180) % 360)

    def test_a_spectroscopic_orbit_has_no_inclination(self):
        item = elements.gaia_elements(
            KEPLER_16_GAIA | {"nss_solution_type": "SB1", "arg_periastron": 10.0}, 0
        )
        assert item is not None
        assert item.inclination is None and item.arg_periastron == 190.0


# A Gaia DR4 orbit row with round Campbell elements.
DR4_ORBIT = KEPLER_16_GAIA | {
    "nss_solution_type": "Orbital",
    "semi_major_axis": 3.0,
    "inclination": 60.0,
    "pos_ascending_node": 30.0,
    "arg_periastron": 100.0,
    "t_periastron": 10.0,
}


class TestGaiaDr4:
    """Gaia orbits: the Campbell elements and the J2017.5 periastron times."""

    def test_an_orbital_solution_takes_its_campbell_elements(self):
        item = elements.gaia_elements(DR4_ORBIT | {"fluxratio": None}, 0)
        assert item is not None
        assert (item.inclination, item.node) == (60.0, 30.0)
        assert not item.node_ascending and item.arg_periastron is None

    def test_the_velocities_fix_the_ascending_node(self):
        orbit = DR4_ORBIT | {"nss_solution_type": "AstroSpectroSB1"}
        item = elements.gaia_elements(orbit, 0)
        assert item is not None and item.node_ascending and item.omega_fixed
        assert item.node == 30.0
        # The published ω is the primary's.
        assert item.arg_periastron == 280.0

    def test_the_photocentre_gives_the_relative_orbit(self):
        item = elements.gaia_elements(DR4_ORBIT, 0)
        assert item is not None
        gaia = KEPLER_16_GAIA
        share = gaia["m2"] / (gaia["m1"] + gaia["m2"])
        light = gaia["fluxratio"] / (1 + gaia["fluxratio"])
        parallax = gaia["parallax_nss"]
        assert item.a_au == pytest.approx(3.0 / (share - light) / parallax)
        assert item.arg_periastron == 280.0

    def test_the_angles_are_normalised(self):
        orbit = DR4_ORBIT | {"nss_solution_type": "AstroSpectroSB1"}
        item = elements.gaia_elements(orbit | {"arg_periastron": -40.0}, 0)
        assert item is not None and item.node == 30.0
        # The primary's -40° is the secondary's 140°.
        assert item.arg_periastron == pytest.approx(140.0)
        found = elements.campbell(orbit | {"arg_periastron": -40.0})
        assert found is not None and found[3] == 320.0

    def test_a_node_without_velocities_folds_with_omega(self):
        found = elements.campbell(
            DR4_ORBIT | {"pos_ascending_node": 250.0, "arg_periastron": -40.0}
        )
        assert found is not None
        assert found[2:] == (70.0, 140.0, False)

    def test_esinw_and_ecosw_give_e_and_omega(self):
        orbit = DR4_ORBIT | {
            "nss_solution_type": "EclipsingBinary",
            "eccentricity": None,
            "arg_periastron": None,
            "esinw": 0.3,
            "ecosw": -0.4,
        }
        item = elements.gaia_elements(orbit, 0)
        assert item is not None
        assert item.eccentricity == pytest.approx(0.5)
        omega = math.degrees(math.atan2(0.3, -0.4))
        # Gaia's ω is the primary's; the drawn one is the secondary's.
        assert item.arg_periastron == pytest.approx((omega + 180) % 360)
        assert "esinw" in elements.GAIA_ELEMENTS

    def test_a_vimo_axis_is_the_variable_star(self):
        item = elements.gaia_elements(DR4_ORBIT | {"nss_solution_type": "VIMO"}, 0)
        assert item is not None and item.inclination == 60.0
        assert item.a_au is None and item.arg_periastron is None

    def test_no_campbell_elements_no_orbit(self):
        assert elements.gaia_elements(DR4_ORBIT | {"semi_major_axis": None}, 0) is None

    def test_the_periastron_counts_from_j2017_5(self):
        item = elements.gaia_elements(DR4_ORBIT, 0)
        assert item is not None
        assert item.epoch == pytest.approx(2_457_936.875 + 10.0)


def _pulsar(**values: str) -> Pulsar:
    """An ATNF entry with `values` as published, each with the reference r."""
    return Pulsar("J0437-4715", values={k: (v, None, "r") for k, v in values.items()})


# J0437-4715 in ATNF 2.9.0 (Reardon et al. 2024): the masses are 1.44 and
# 0.224 M☉.
J0437 = {
    "PB": "5.7410459",
    "A1": "3.36671463",
    "ECC": "1.91805E-5",
    "OM": "1.358",
    "T0": "54530.17223",
    "KIN": "137.506",
    "M2": "0.224",
}


class TestTiming:
    """The timing orbit of a binary pulsar: the companion's about the
    pulsar, with the masses that the mass function gives."""

    def test_an_orbit_with_m2(self):
        found = elements.timing_elements(_pulsar(**J0437), 3)
        assert found is not None
        assert (found.source, found.row, found.references) == ("atnf-psrcat", 3, ("r",))
        assert found.mass1 == pytest.approx(1.445, abs=1e-3)
        assert found.mass2 == pytest.approx(0.224)
        assert found.a_au == pytest.approx(0.0744, abs=1e-4)
        assert found.inclination == pytest.approx(137.506)
        assert found.arg_periastron == pytest.approx(181.358)
        assert found.omega_fixed and not found.assumed
        assert found.node is None
        assert (found.epoch, found.mean_anomaly, found.phase) == (
            pytest.approx(54530.17223 + 2_400_000.5),
            0.0,
            elements.PERIASTRON,
        )

    def test_the_mass_ratio_gives_the_masses(self):
        """MASS_Q is M₁/M₂: the same orbit as with M2."""
        q = str(1.445 / 0.224)
        with_q = elements.timing_elements(_pulsar(**J0437), 0)
        values = {k: v for k, v in J0437.items() if k != "M2"} | {"MASS_Q": q}
        found = elements.timing_elements(_pulsar(**values), 0)
        assert with_q is not None and found is not None
        assert found.mass2 == pytest.approx(0.224, rel=1e-3)
        assert found.a_au == pytest.approx(0.0744, abs=1e-4)

    def test_ell1(self):
        """EPS1 = e sin ω and EPS2 = e cos ω; at TASC the pulsar is at its
        ascending node, ω + ν = 0, so periastron comes ω/360 of Pb after it in
        a near-circular orbit: 2 d after TASC, or 6 d before. SINI gives i in
        [0°, 90°]."""
        values = {
            "PB": "8.0",
            "A1": "11.0",
            "EPS1": "1E-6",
            "EPS2": "0",
            "TASC": "56000.0",
            "SINI": "0.5",
            "M2": "0.5",
        }
        found = elements.timing_elements(_pulsar(**values), 0)
        assert found is not None
        assert found.eccentricity == pytest.approx(1e-6)
        assert found.arg_periastron == pytest.approx(270.0)
        assert found.inclination == pytest.approx(30.0)
        assert found.epoch == pytest.approx(55994.0 + 2_400_000.5, abs=1e-4)

    def test_a_circular_orbit(self):
        values = {k: v for k, v in J0437.items() if k not in ("ECC", "OM")}
        found = elements.timing_elements(_pulsar(**values), 0)
        assert found is not None
        assert found.eccentricity == 0.0
        assert found.arg_periastron == elements.CIRCULAR_OMEGA
        assert found.assumed == {"eccentricity", "arg_periastron"}
        assert not found.omega_fixed

    @pytest.mark.parametrize("left_out", ["KIN", "A1", "PB"])
    def test_nothing_else_is_assumed(self, left_out):
        """No inclination, x or period: no orbit."""
        values = {k: v for k, v in J0437.items() if k != left_out}
        assert elements.timing_elements(_pulsar(**values), 0) is None

    def test_with_no_mass_the_pulsar_mass_is_assumed(self):
        """The mass function of J0437 with M₁ = 1.35 M☉ gives the companion
        a mass that keeps f, and the orbit names its masses assumed."""
        values = {k: v for k, v in J0437.items() if k != "M2"}
        found = elements.timing_elements(_pulsar(**values), 0)
        assert found is not None
        assert found.mass1 is not None and found.mass2 is not None
        assert found.mass1 == pytest.approx(elements.ASSUMED_PULSAR_MASS)
        assert found.mass2 == pytest.approx(0.214, abs=1e-3)
        assert found.assumed == {elements.ASSUMED_MASSES}
        total = found.mass1 + found.mass2
        sin_i = math.sin(math.radians(137.506))
        f = (found.mass2 * sin_i) ** 3 / total**2
        assert f == pytest.approx((0.224 * sin_i) ** 3 / (1.445 + 0.224) ** 2, rel=1e-3)

    @pytest.mark.parametrize("f", [1e-9, 0.0053, 0.3, 5.0])
    def test_the_companion_mass_solves_the_mass_function(self, f):
        sin_i = 0.8
        m2 = elements.companion_mass(f, sin_i, 1.35)
        assert (m2 * sin_i) ** 3 / (1.35 + m2) ** 2 == pytest.approx(f, rel=1e-9)
