"""Tests for the mass, radius and surface temperature of the pulsars' neutron
stars: the readers of Freire's masses and the Ioffe table, the name match,
the age fit and the order of the temperatures."""

import math
from collections import Counter
from pathlib import Path

import pytest

from space_map_data.constants.stars import nicer
from space_map_data.export.extrasolar.citations import ADS_URL, cite
from space_map_data.extrasolar.pulsars import catalogues
from space_map_data.extrasolar.pulsars.catalogues import (
    CCO,
    HOT_SPOTS,
    ORDINARY,
    UPPER_LIMITS,
    XINS,
    Bounded,
    Cooling,
    Magnetar,
    SystemMasses,
    bracketed,
)
from space_map_data.extrasolar.pulsars.neutron_stars import (
    AGE,
    EV_KELVIN,
    MEASURED,
    AgeFit,
    NameIndex,
    Row,
    cooling_temperature,
    fit_age,
    name_keys,
    nearby_names,
    neutron_star_values,
)
from space_map_data.extrasolar.tables import (
    ATNF_PSRCAT,
    FREIRE_NS_MASSES,
    IOFFE_COOLING,
    MCGILL_MAGNETARS,
)

MASSES = (
    "J0737-3039A\t044.054\t0000.10225\t0001.41503 \t0.08777702(6)\t2.587052(+9/-7)"
    "\t1.338185(+12/-14) 1.248868(+13/-11)\tDNS\n"
    "J0337+1715\t365.953\t0001.62940\t0001.21753\t0.000699036(+37/−42)\t0"
    "\t\t1.4380(+12/-11)\t0.19755(+15/-14)\tPSR-WD\n"
    "                   0327.25512  0074.67237   0.0352911721(+20/−28)"
    "\t                        0.41012(+31/-29)\t\tWD\n"
    "J0348+0432\t025.561\t0000.10242\t0000.14098\t0.0000020(10)\t0\t\t2.01(4)"
    "\t\t0.172(3)\t\tPSR-WD\n"
    "e\t\t\t\t\t\t\t\t\t\t\t1.806(36)\t0.154(3)\n"
)


def cooling_line(name: str, numbers: str, *papers: str | tuple[str, str]) -> str:
    """A row of the Ioffe table, its papers linked to ADS: a bibcode of a
    spectral paper, labelled S, or a bibcode and its label, as "D A S" for a
    paper of the distance, the age and the spectrum."""
    links = "".join(
        f' <a href="https://ui.adsabs.harvard.edu/abs/{code}" target="ADS"'
        f' title="A paper">{label}</a>'
        for code, label in (
            (paper, "S") if isinstance(paper, str) else paper for paper in papers
        )
    )
    return (
        f' <a href="https://simbad.cfa.harvard.edu/simbad/sim-id?Ident=x"'
        f' target="_top">{name}</a>   Collinder 106 (?)   {numbers}   D{links}\n'
    )


def cooling_page(*sections: tuple[str, list[str]]) -> str:
    body = "".join(
        f"       {heading}:\n{''.join(rows)}----\n" for heading, rows in sections
    )
    return f"<HTML><PRE>=====\n  Name   header\n{body}=====\n</PRE></HTML>"


# Distance, P, Ṗ, B, t_c, t*, L, then T∞ min, mid, max in eV.
def numbers(period: str, field: str, age: str, t: str) -> str:
    return f"0.2 0.3 0.4  {period} 1e-14 {field} {age}  --- --- ---  0.1 0.2 0.3  {t}"


IOFFE = cooling_page(
    (
        "Weakly magnetized (CCO-like) neutron stars",
        [
            cooling_line(
                "RX J0822.0-4300", numbers("0.113", "2.9e10", "2.54e8", "240 --- 475")
            )
        ],
    ),
    (
        "Ordinary pulsars",
        [
            cooling_line(
                "PSR B0833-45",
                numbers("0.0893", "3.4e12", "1.13e4", "56 57 60"),
                "2001ApJ...552L.129P",
                ("2007A&amp;A...467.1209H", "D A S"),
                ("2003ApJ...596.1137D", "D"),
            ),
        ],
    ),
    (
        "Upper limits",
        [
            cooling_line(
                "PSR B0531+21", numbers("0.0334", "3.8e12", "1.26e3", "--- --- 180")
            )
        ],
    ),
    (
        "Small hot spots",
        [
            cooling_line(
                "PSR B1929+10", numbers("0.227", "5.2e11", "3.11e6", "270 300 320")
            )
        ],
    ),
)


class TestReaders:
    @pytest.mark.parametrize(
        ("text", "found"),
        [
            ("1.418(44)", Bounded(1.418, 0.044, 0.044)),
            ("1.49(+23/-20)", Bounded(1.49, 0.23, 0.20)),
            ("1.4(+3/−2)", Bounded(1.4, 0.3, 0.2)),
            ("2.01(4)", Bounded(2.01, 0.04, 0.04)),
            ("0", None),
        ],
    )
    def test_an_error_in_brackets_counts_in_the_last_digits(self, text, found):
        assert bracketed(text) == found

    def test_the_first_measurement_of_each_system(self, tmp_path: Path):
        path = tmp_path / "NS_masses.txt"
        path.write_text(MASSES, encoding="utf-8")
        found = {row.name: row for row in catalogues.read_masses(path)}
        # The outer orbit of the triple and the other measurement are left out.
        assert list(found) == ["J0737-3039A", "J0337+1715", "J0348+0432"]
        assert found["J0348+0432"].mass == Bounded(2.01, 0.04, 0.04)
        assert found["J0737-3039A"].companion == Bounded(1.248868, 0.000013, 0.000011)
        assert found["J0737-3039A"].kind == "DNS"
        assert found["J0737-3039A"].period == pytest.approx(1 / 44.054)

    def test_the_ioffe_table(self, tmp_path: Path):
        path = tmp_path / "cooldat.html"
        path.write_text(IOFFE, encoding="utf-8")
        found = {row.name: row for row in catalogues.read_cooling(path)}
        vela = found["PSR B0833-45"]
        assert (vela.section, vela.period, vela.b_surface, vela.age) == (
            ORDINARY,
            0.0893,
            3.4e12,
            1.13e4,
        )
        assert (vela.t_min, vela.t_mid, vela.t_max) == (56, 57, 60)
        assert vela.references == ("2001ApJ...552L.129P", "2007A&A...467.1209H")
        cco = found["RX J0822.0-4300"]
        assert (cco.section, cco.t_mid) == (CCO, None)
        assert found["PSR B0531+21"].section == UPPER_LIMITS
        assert found["PSR B1929+10"].section == HOT_SPOTS


def cooling(
    name="X", section=ORDINARY, age=1e4, t=(50.0, 60.0, 70.0), b=1e12, period=0.1
):
    return Cooling(name, section, period, b, age, *t, ())


class TestTemperatures:
    def test_the_mid_value_in_kelvin(self):
        assert cooling_temperature(cooling()) == pytest.approx(
            (60 * EV_KELVIN, 50 * EV_KELVIN, 70 * EV_KELVIN)
        )

    def test_a_range_takes_its_middle_in_log(self):
        found = cooling_temperature(cooling(t=(40.0, None, 90.0)))
        assert found == pytest.approx((60 * EV_KELVIN, 40 * EV_KELVIN, 90 * EV_KELVIN))

    @pytest.mark.parametrize("section", [UPPER_LIMITS, HOT_SPOTS])
    def test_no_whole_surface_fit(self, section):
        assert cooling_temperature(cooling(section=section)) is None

    def test_the_age_fit(self):
        rows = [
            cooling(age=age, t=(None, 10 ** (2 - 0.1 * math.log10(age)), None))
            for age in (1e3, 1e4, 1e5, 1e6)
        ]
        # Out of the range, of another section, or of a high field: left out.
        rows += [
            cooling(age=1e7, t=(None, 1.0, None)),
            cooling(age=1e4, section=XINS, t=(None, 1.0, None)),
            cooling(age=1e4, b=1e14, t=(None, 1.0, None)),
        ]
        fit = fit_age(rows)
        assert fit.count == 4
        assert fit.slope == pytest.approx(-0.1)
        assert fit.intercept == pytest.approx(2 + math.log10(EV_KELVIN))
        assert fit.spread == pytest.approx(0.0, abs=1e-9)

    def test_the_bounds_of_an_estimate_are_its_spread(self):
        value, lower, upper = AgeFit(6.0, 0.0, 0.2, 10).temperature(1e4)
        assert value == pytest.approx(1e6)
        assert (lower, upper) == pytest.approx((10**5.8, 10**6.2))


class TestNames:
    @pytest.mark.parametrize(
        ("name", "keys"),
        [
            ("PSR B0833-45", ["B0833-45"]),
            ("CXOU J185238.6+004020", ["CXOU J185238.6+004020", "J1852+0040"]),
            # 08h21.95m to 08h22.05m: ATNF's J0821-4300.
            ("RX J0822.0-4300", ["RX J0822.0-4300", "J0821-4300", "J0822-4300"]),
            ("1E 1207.4-5209", ["1E 1207.4-5209", "J1210-5226"]),
        ],
    )
    def test_the_names_of_a_row(self, name, keys):
        assert name_keys(name) == keys

    def test_the_names_one_arcmin_away(self):
        assert nearby_names("J1807-2500B") == ["J1807-2501B", "J1807-2459B"]
        assert nearby_names("1E 1207.4-5209") == []

    def index(self):
        return NameIndex(
            [
                (("J1943+2210",), 0, 0.00508),
                (("J1943+2210_P",), 1, 0.01287),
                (("J1910-5959A",), 2, 0.00327),
                (("J0835-4510", "B0833-45"), 3, 0.0893),
                (("J2000+2000",), 4, None),
                (("J2000+2000_P",), 5, None),
            ]
        )

    def test_a_b_name(self):
        assert self.index().find("PSR B0833-45", 0.0893) == 3

    def test_a_name_of_another_period_falls_to_the_beam_position(self):
        assert self.index().find("J1943+2210", 0.01287) == 1

    def test_a_name_that_moved(self):
        index = self.index()
        assert index.find("J1910-5958A", 0.00327) == 2
        # Only a period tells that the nearby pulsar is the same one.
        assert index.find("J1910-5958A") == "no name"

    def test_a_period_that_disagrees(self):
        assert self.index().find("B0833-45", 0.5) == "period"

    def test_the_name_comes_before_the_beam_position(self):
        assert self.index().find("J2000+2000") == 4


def row(
    name: str,
    source: str = ATNF_PSRCAT,
    period: float | None = 0.5,
    age: float | None = 1e4,
    b: float | None = 1e12,
    magnetar: bool = False,
    kt: float | None = None,
) -> Row:
    values = None
    if source == MCGILL_MAGNETARS:
        values = Magnetar(
            name, 0, 0, None, None, period, None, None, None, b, None, age,
            None, None, None, None, None, False, kt, 0.02, 0.01, "abc+01",
        )  # fmt: skip
    return Row(source, (name,), magnetar, period, age, b, values)


FIT = [
    cooling(name=f"PSR J00{n}0+0000", age=age, t=(None, 60.0, None))
    for n, age in enumerate((1e3, 1e4, 1e5))
]


class TestValues:
    def values(self, rows, masses=(), cooling=(), twins=frozenset()):
        return neutron_star_values(rows, masses, [*cooling, *FIT], twins, Counter())

    def test_the_order_of_the_temperatures(self):
        rows = [
            row("J0835-4510"),
            row("J1001+1001"),
            row("SGR 1001+10", MCGILL_MAGNETARS, period=5.0, magnetar=True, kt=0.4),
            row("J1002+1002", magnetar=True),
            row("J1003+1003", period=0.002),
            row("J1004+1004", b=5e13),
            row("J1005+1005", age=1e7),
            row("J1006+1006"),
        ]
        found = self.values(
            rows,
            # With no age, out of the fit.
            cooling=[
                cooling(
                    name="PSR J0835-4510", age=None, t=(56.0, 57.0, 60.0), period=None
                )
            ],
            twins=frozenset({7}),
        )
        assert found[0]["surface_temperature"] == pytest.approx(57 * EV_KELVIN)
        assert found[0]["surface_temperature_basis"] == MEASURED
        assert found[0]["surface_temperature_reference"] == {
            "source": IOFFE_COOLING,
            "reference": None,
        }
        assert found[1]["surface_temperature_basis"] == AGE
        assert found[1]["surface_temperature"] == pytest.approx(60 * EV_KELVIN)
        magnetar = found[2]
        assert magnetar["surface_temperature"] == pytest.approx(400 * EV_KELVIN)
        assert magnetar["surface_temperature_lower"] == pytest.approx(390 * EV_KELVIN)
        assert magnetar["surface_temperature_upper"] == pytest.approx(420 * EV_KELVIN)
        assert magnetar["surface_temperature_reference"] == {
            "source": MCGILL_MAGNETARS,
            "reference": "abc+01",
        }
        # A magnetar, a millisecond pulsar, a high field, an old pulsar and
        # the twin of a McGill magnetar get no estimate.
        for at in range(3, 8):
            assert "surface_temperature" not in found[at]

    def test_freire_before_nicer(self):
        rows = [row(name) for name in nicer.MEASUREMENTS]
        rows += [row("J0737-3039A", period=None), row("J0737-3039B", period=None)]
        masses = [
            SystemMasses(
                "J0437-4715", None, Bounded(1.418, 0.044, 0.044), None, "PSR-WD"
            ),
            SystemMasses(
                "J0737-3039A",
                None,
                Bounded(1.338, 0.001, 0.001),
                Bounded(1.249, 0.001, 0.001),
                "DNS",
            ),
        ]
        found = self.values(rows, masses)
        by_name = dict(zip([r.names[0] for r in rows], found, strict=True))
        timing = by_name["J0437-4715"]
        assert timing["mass"] == 1.418
        assert timing["mass_lower"] == pytest.approx(1.374)
        assert timing["mass_reference"] == {
            "source": FREIRE_NS_MASSES,
            "reference": None,
        }
        assert timing["radius_reference"] == {
            "source": "literature",
            "reference": "choudhury_2024",
        }
        paper = by_name["J0030+0451"]
        assert (paper["mass"], paper["mass_upper"]) == pytest.approx((1.70, 1.88))
        assert paper["mass_reference"]["reference"] == "vinciguerra_2024"
        assert (paper["radius_lower"], paper["radius_upper"]) == pytest.approx(
            (13.39, 15.32)
        )
        assert by_name["J0737-3039B"]["mass"] == 1.249


class TestCitations:
    def test_an_ioffe_temperature_links_its_first_paper(self):
        found = cite(
            {
                "source": IOFFE_COOLING,
                "reference": "2005ApJ...623.1051D, 2014ApJ...793...88M",
            }
        )
        assert found["url"] == ADS_URL + "2005ApJ...623.1051D"

    def test_a_catalogue_value_cites_its_catalogue(self):
        assert cite({"source": IOFFE_COOLING, "reference": None})["short"] == (
            "Potekhin et al. 2020"
        )
        assert cite({"source": FREIRE_NS_MASSES, "reference": None})["url"].endswith(
            "NS_masses.html"
        )
        found = cite({"source": MCGILL_MAGNETARS, "reference": "rni+07"})
        assert (found["reference"], found["short"]) == (
            "rni+07",
            "Olausen & Kaspi 2014",
        )

    def test_every_nicer_value_cites_its_paper(self):
        for item in nicer.MEASUREMENTS.values():
            assert cite({"source": "literature", "reference": item.reference})["url"]
