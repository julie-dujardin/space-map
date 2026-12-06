"""Ages of solar-system bodies read from papers.

An entry is keyed by the NAIF id of the body. Each age says what it dates
(a name of KINDS), in which frame, and in the unit that its paper prints. A
value has the bounds of its paper. A range has both bounds and no value. A
limit has one bound alone. Each age cites works of REFERENCES by their keys,
and a work is cited only for a result that it gives itself.
"""

from typing import NamedTuple

from space_map_data.constants.measured_shapes import Reference

# What an age dates.
KINDS = {
    "formation": "the body formed",
    "accretion_midpoint": "the body reached about half of its mass",
    "core_formation": "the core separated from the mantle, or grew",
    "differentiation": "the mantle separated from the crust",
    "surface": "crater-retention age of the surface, or of `feature`",
    "oldest_surface": "crater-retention age of the oldest terrain",
    "ring_exposure": "time the rings have collected micrometeoroid dust",
    "parent_body_accretion": "the body that this one is a fragment of formed",
}

# Years before present.
BEFORE_PRESENT = "before_present"
# Years after the calcium-aluminium-rich inclusions formed. Each paper here
# takes them as the start of the Solar System.
AFTER_CAIS = "after_cais"
FRAMES = frozenset({BEFORE_PRESENT, AFTER_CAIS})

GYR = "Gyr"
MYR = "Myr"
UNITS = frozenset({GYR, MYR})


class Age(NamedTuple):
    kind: str
    frame: str
    unit: str
    references: tuple[str, ...]
    value: float | None = None
    lower: float | None = None
    upper: float | None = None
    # The IAU name of the surface feature that a `surface` age is of.
    feature: str | None = None


REFERENCES: dict[str, Reference] = {
    "bierhaus_2022": Reference(
        "Bierhaus et al. 2022 (Nat. Geosci. 15, 440)",
        "https://doi.org/10.1038/s41561-022-00914-5",
    ),
    "bierhaus_2025": Reference(
        "Bierhaus et al. 2025 (PSJ 6, 299)",
        "https://doi.org/10.3847/PSJ/ae1968",
    ),
    "bouvier_2018": Reference(
        "Bouvier et al. 2018 (Nature 558, 586)",
        "https://doi.org/10.1038/s41586-018-0222-z",
    ),
    "chapman_1996_gaspra": Reference(
        "Chapman et al. 1996 (Icarus 120, 231)",
        "https://doi.org/10.1006/icar.1996.0048",
    ),
    "chapman_1996_ida": Reference(
        "Chapman et al. 1996 (Icarus 120, 77)",
        "https://doi.org/10.1006/icar.1996.0038",
    ),
    "charnoz_2010": Reference(
        "Charnoz, Salmon & Crida 2010 (Nature 465, 752)",
        "https://doi.org/10.1038/nature09096",
    ),
    "connelly_2012": Reference(
        "Connelly et al. 2012 (Science 338, 651)",
        "https://doi.org/10.1126/science.1226919",
    ),
    "dauphas_2011": Reference(
        "Dauphas & Pourmand 2011 (Nature 473, 489)",
        "https://doi.org/10.1038/nature10077",
    ),
    "gillmann_2024": Reference(
        "Gillmann et al. 2024 (Treatise on Geochemistry, 3rd ed.)",
        "https://doi.org/10.1016/B978-0-323-99762-1.00110-2",
    ),
    "hiesinger_2016": Reference(
        "Hiesinger et al. 2016 (Science 353, aaf4759)",
        "https://doi.org/10.1126/science.aaf4759",
    ),
    "kempf_2023": Reference(
        "Kempf et al. 2023 (Sci. Adv. 9, eadf8537)",
        "https://doi.org/10.1126/sciadv.adf8537",
    ),
    "kirchoff_2022": Reference(
        "Kirchoff et al. 2022 (PSJ 3, 42)",
        "https://doi.org/10.3847/PSJ/ac42d7",
    ),
    "kleine_walker_2017": Reference(
        "Kleine & Walker 2017 (Annu. Rev. Earth Planet. Sci. 45, 389)",
        "https://doi.org/10.1146/annurev-earth-063016-020037",
    ),
    "kruijer_2017": Reference(
        "Kruijer et al. 2017 (PNAS 114, 6712)",
        "https://doi.org/10.1073/pnas.1704461114",
    ),
    "marchi_2010": Reference(
        "Marchi et al. 2010 (PSS 58, 1116)",
        "https://doi.org/10.1016/j.pss.2010.03.017",
    ),
    "marchi_2013": Reference(
        "Marchi et al. 2013 (Nature 499, 59)",
        "https://doi.org/10.1038/nature12280",
    ),
    "nakamura_2023": Reference(
        "Nakamura et al. 2023 (Science 379, eabn8671)",
        "https://doi.org/10.1126/science.abn8671",
    ),
    "neish_2012": Reference(
        "Neish & Lorenz 2012 (PSS 60, 26)",
        "https://doi.org/10.1016/j.pss.2011.02.016",
    ),
    "nimmo_2024": Reference(
        "Nimmo, Kleine & Morbidelli 2024 (Nature 636, 598)",
        "https://doi.org/10.1038/s41586-024-08231-0",
    ),
    "patterson_1956": Reference(
        "Patterson 1956 (Geochim. Cosmochim. Acta 10, 230)",
        "https://doi.org/10.1016/0016-7037(56)90036-9",
    ),
    "schenk_2021": Reference(
        "Schenk et al. 2021 (Meteorit. Planet. Sci. 57, 22)",
        "https://doi.org/10.1111/maps.13772",
    ),
    "schenk_zahnle_2007": Reference(
        "Schenk & Zahnle 2007 (Icarus 192, 135)",
        "https://doi.org/10.1016/j.icarus.2007.07.004",
    ),
    "schmedemann_2014": Reference(
        "Schmedemann et al. 2014 (PSS 102, 152)",
        "https://doi.org/10.1016/j.pss.2014.04.009",
    ),
    "sierks_2011": Reference(
        "Sierks et al. 2011 (Science 334, 487)",
        "https://doi.org/10.1126/science.1207325",
    ),
    "singer_2021": Reference(
        "Singer et al. 2021 (The Pluto System After New Horizons)",
        "https://doi.org/10.2458/azu_uapress_9780816540945-ch006",
    ),
    "spencer_2020": Reference(
        "Spencer et al. 2020 (Science 367, eaay3999)",
        "https://doi.org/10.1126/science.aay3999",
    ),
    "sugita_2019": Reference(
        "Sugita et al. 2019 (Science 364, eaaw0422)",
        "https://doi.org/10.1126/science.aaw0422",
    ),
    "tang_2012": Reference(
        "Tang & Dauphas 2012 (EPSL 359-360, 248)",
        "https://doi.org/10.1016/j.epsl.2012.10.011",
    ),
    "tatsumi_2018": Reference(
        "Tatsumi & Sugita 2018 (Icarus 300, 227)",
        "https://doi.org/10.1016/j.icarus.2017.09.004",
    ),
    "trinquier_2008": Reference(
        "Trinquier et al. 2008 (Geochim. Cosmochim. Acta 72, 5146)",
        "https://doi.org/10.1016/j.gca.2008.03.023",
    ),
    "yokoyama_2023": Reference(
        "Yokoyama et al. 2023 (Science 379, eabn7850)",
        "https://doi.org/10.1126/science.abn7850",
    ),
    "zahnle_2003": Reference(
        "Zahnle et al. 2003 (Icarus 163, 263)",
        "https://doi.org/10.1016/S0019-1035(03)00048-4",
    ),
}

# Zahnle et al. 2003 give a surface age for each of two impactor populations,
# Case A and Case B, and choose neither. An age from that work is the range
# of the two cases.
_ZAHNLE = ("zahnle_2003",)
# The moons of Uranus, Table 1. The paper takes the case of Zahnle et al.
# 2003 that fits each terrain, and no age above 4.5 Ga. An age with that
# limit as its upper error is a range here.
_KIRCHOFF = ("kirchoff_2022",)
_SCHMEDEMANN = ("schmedemann_2014",)
_SINGER = ("singer_2021",)

# Accreted from ring material that spread past the Roche limit, in the
# paper's simulation.
_RING_EDGE_MOON = (
    Age("formation", BEFORE_PRESENT, MYR, ("charnoz_2010",), lower=1, upper=10),
)
_TETHYS_DIONE_RHEA = (Age("surface", BEFORE_PRESENT, GYR, _ZAHNLE, lower=1, upper=4),)

AGES: dict[int, tuple[Age, ...]] = {
    # Sun. The Pb-Pb age of CAI 22E, which the paper prefers to its pooled
    # mean of 4567.30 ± 0.16 Ma for the formation of the Solar System.
    10: (
        Age(
            "formation",
            BEFORE_PRESENT,
            MYR,
            ("connelly_2012",),
            4567.35,
            4567.07,
            4567.63,
        ),
    ),
    # Mercury. The northern heavily cratered terrains.
    199: (
        Age(
            "oldest_surface",
            BEFORE_PRESENT,
            GYR,
            ("marchi_2013",),
            lower=4.0,
            upper=4.1,
        ),
    ),
    # Venus. The spread of the published crater ages.
    299: (
        Age("surface", BEFORE_PRESENT, MYR, ("gillmann_2024",), lower=250, upper=1000),
    ),
    # Earth. The lead isochron age: "the time since the earth attained its
    # present mass". The two-stage Hf-W age of 34 ± 3 Myr is the earliest end
    # of core formation, so it is a lower limit.
    399: (
        Age("formation", BEFORE_PRESENT, GYR, ("patterson_1956",), 4.55, 4.48, 4.62),
        Age("core_formation", AFTER_CAIS, MYR, ("kleine_walker_2017",), lower=34),
    ),
    # Moon. The papers disagree: at least 4.51 Ga (Barboni et al. 2017),
    # about 50 Myr after the CAIs (Thiemens et al. 2019), 4.425 ± 0.025 Ga
    # (Maurice et al. 2020). Their evidence does not settle it. This range is
    # of the one paper that weighs them all: it holds the first two, and its
    # young end meets the third.
    301: (
        Age("formation", BEFORE_PRESENT, GYR, ("nimmo_2024",), lower=4.43, upper=4.53),
    ),
    # Mars. The Hf-W growth time, at the 95% level, then the limit on the end
    # of accretion, core formation and magma-ocean crystallisation.
    499: (
        Age("accretion_midpoint", AFTER_CAIS, MYR, ("dauphas_2011",), 1.8, 0.8, 2.7),
        Age("formation", AFTER_CAIS, MYR, ("bouvier_2018",), upper=20),
    ),
    # Phobos. Each range runs from Case B (a captured asteroid) to Case A
    # (always in orbit of Mars). The paper chooses neither.
    401: (
        Age("surface", BEFORE_PRESENT, GYR, _SCHMEDEMANN, lower=3.50, upper=4.27),
        Age(
            "surface",
            BEFORE_PRESENT,
            GYR,
            _SCHMEDEMANN,
            lower=2.64,
            upper=4.15,
            feature="Stickney",
        ),
    ),
    # Jupiter. The core reached about 20 Earth masses. The paper assumes that
    # Jupiter kept the two meteorite reservoirs apart.
    599: (Age("core_formation", AFTER_CAIS, MYR, ("kruijer_2017",), upper=1),),
    # Saturn's rings. The limit is 100 to 400 Myr over the measured dust flux,
    # for rings that began as pure ice. No paper measures when the rings
    # formed: 10 to 100 Myr from their mass (Iess et al. 2019) and at least
    # 2 Gyr from viscous spreading (Crida et al. 2019) rest on models, so the
    # entry has no formation age.
    699: (Age("ring_exposure", BEFORE_PRESENT, MYR, ("kempf_2023",), upper=400),),
    610: _RING_EDGE_MOON,  # Janus
    611: _RING_EDGE_MOON,  # Epimetheus
    615: _RING_EDGE_MOON,  # Atlas
    616: _RING_EDGE_MOON,  # Prometheus
    617: _RING_EDGE_MOON,  # Pandora
    # Mimas
    601: (Age("surface", BEFORE_PRESENT, GYR, _ZAHNLE, lower=0.4, upper=1.3),),
    603: _TETHYS_DIONE_RHEA,
    604: _TETHYS_DIONE_RHEA,
    605: _TETHYS_DIONE_RHEA,
    # Titan. The range of two crater-scaling models.
    606: (Age("surface", BEFORE_PRESENT, GYR, ("neish_2012",), lower=0.2, upper=1),),
    # Europa
    502: (Age("surface", BEFORE_PRESENT, MYR, _ZAHNLE, lower=30, upper=70),),
    # Ganymede. The paper calls its 2 Gyr of the bright terrain circular.
    503: (Age("surface", BEFORE_PRESENT, MYR, _ZAHNLE, 800, feature="Gilgamesh"),),
    # Callisto
    504: (
        Age("surface", BEFORE_PRESENT, GYR, _ZAHNLE, 2, feature="Lofn"),
        Age("surface", BEFORE_PRESENT, GYR, _ZAHNLE, 2, feature="Valhalla"),
    ),
    # Ariel. The cratered terrain.
    701: (Age("oldest_surface", BEFORE_PRESENT, GYR, _KIRCHOFF, 1.3, 0.7, 3.3),),
    # Umbriel
    702: (Age("surface", BEFORE_PRESENT, GYR, _KIRCHOFF, lower=4.3, upper=4.5),),
    # Titania. The cratered terrain.
    703: (Age("oldest_surface", BEFORE_PRESENT, GYR, _KIRCHOFF, lower=3.6, upper=4.5),),
    # Oberon
    704: (Age("surface", BEFORE_PRESENT, GYR, _KIRCHOFF, 4.5),),
    # Miranda. The dense cratered terrain, then two coronae.
    705: (
        Age("oldest_surface", BEFORE_PRESENT, GYR, _KIRCHOFF, 3.4, 2.5, 4.5),
        Age(
            "surface",
            BEFORE_PRESENT,
            GYR,
            _KIRCHOFF,
            1.2,
            0.4,
            3.1,
            feature="Elsinore Corona",
        ),
        Age(
            "surface",
            BEFORE_PRESENT,
            GYR,
            _KIRCHOFF,
            0.1,
            0.0,
            0.5,
            feature="Inverness Corona",
        ),
    ),
    # Triton. The paper's conclusion. Its own model gives under 10 Myr.
    801: (Age("surface", BEFORE_PRESENT, MYR, ("schenk_zahnle_2007",), upper=100),),
    # Pluto. The heavily cratered terrains. Sputnik Planitia has no craters.
    999: (Age("oldest_surface", BEFORE_PRESENT, GYR, _SINGER, lower=4),),
    # Charon. Vulcan Planitia and the northern terrains.
    901: (Age("surface", BEFORE_PRESENT, GYR, _SINGER, lower=4),),
    # Ceres. The smooth deposits around Kerwan, from the asteroid-derived
    # chronology to the lunar-derived one.
    2000001: (
        Age(
            "surface",
            BEFORE_PRESENT,
            MYR,
            ("hiesinger_2016",),
            lower=550,
            upper=720,
            feature="Kerwan",
        ),
    ),
    # Vesta. Both early ages are of the parent body of the HED meteorites.
    # The Hf-W ages of core formation (3 ± 6 Myr, Kleine et al. 2009; 1 ± 4
    # Myr, Touboul et al. 2015) hold the Fe-Ni one, which has the smallest
    # error. Rheasilvia is "0.8-0.9 ± 0.1 Ga" in the paper.
    2000004: (
        Age("core_formation", AFTER_CAIS, MYR, ("tang_2012",), 3.7, 2.0, 6.2),
        Age("differentiation", AFTER_CAIS, MYR, ("trinquier_2008",), 2.2, 1.1, 3.3),
        Age(
            "surface",
            BEFORE_PRESENT,
            GYR,
            ("schenk_2021",),
            lower=0.7,
            upper=1.0,
            feature="Rheasilvia",
        ),
    ),
    # Lutetia. The Achaia region.
    2000021: (
        Age("oldest_surface", BEFORE_PRESENT, GYR, ("sierks_2011",), 3.6, 3.5, 3.7),
    ),
    # Ida
    2000243: (Age("surface", BEFORE_PRESENT, GYR, ("chapman_1996_ida",), 2),),
    # Gaspra
    2000951: (Age("surface", BEFORE_PRESENT, MYR, ("chapman_1996_gaspra",), 210),),
    # Šteins. The range of the scaling laws.
    2002867: (
        Age("surface", BEFORE_PRESENT, GYR, ("marchi_2010",), lower=0.1, upper=1.6),
    ),
    # Itokawa
    2025143: (
        Age("surface", BEFORE_PRESENT, MYR, ("tatsumi_2018",), lower=3, upper=33),
    ),
    # Bennu. The craters over 100 m. The paper replaces the 0.1 to 1 Gyr of
    # Walsh et al. 2019, which took a stronger surface.
    2101955: (
        Age("surface", BEFORE_PRESENT, MYR, ("bierhaus_2022",), lower=10, upper=65),
    ),
    # Dinkinesh. For a surface strength under 10 Pa.
    2152830: (Age("surface", BEFORE_PRESENT, MYR, ("bierhaus_2025",), 1),),
    # Ryugu. Two thermal models date the parent body: 1.8 to 2.9 Myr and 2 to
    # 4 Myr. The range holds both. The surface range is of two scaling rules.
    2162173: (
        Age(
            "parent_body_accretion",
            AFTER_CAIS,
            MYR,
            ("nakamura_2023", "yokoyama_2023"),
            lower=1.8,
            upper=4,
        ),
        Age("surface", BEFORE_PRESENT, MYR, ("sugita_2019",), lower=10, upper=100),
    ),
    # Arrokoth
    2486958: (Age("surface", BEFORE_PRESENT, GYR, ("spencer_2020",), lower=4),),
}
