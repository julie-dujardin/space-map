"""The masses of the compact objects of X-ray binaries, and the inclinations
of their orbits, read from papers.

An entry is one X-ray binary, keyed by the catalogue and Main_ID of its row
(`extrasolar.sources.xray_binaries`). MEASUREMENTS lists what each paper of
REFERENCES finds of the compact object: a mass with its 1σ errors (`mass`), a
range (`low` and `high`), or a lower limit (`low` alone, such as a mass
function or M sin³ i). `compact` is False where a paper shows the companion
to be a star, not a compact object: its mass is the star's. When the newest
paper finds a star, the binary has no compact object.

`says_black_hole` is the rule: a measurement over MIN_MASS confirms a black
hole, and one under it disagrees. An entry is here when a paper gives a
mass of the compact object, or disagrees with another source's. Each lists
its papers oldest first.

INCLINATIONS has the inclination of the orbit that a paper gives, in deg: a
value with its 1σ errors, or a range. It comes before the catalogues'.

The research behind both is space-map-cache/compact-objects/bh-confirmations.tsv
(`inclination_deg` for INCLINATIONS), with its notes: add an object or an
inclination there, then its entry here, citing the filed paper.
"""

from enum import StrEnum
from typing import NamedTuple

from space_map_data.constants.stars.binaries import Value
from space_map_data.constants.stars.black_holes import MIN_MASS
from space_map_data.constants.stars.literature import Reference, StarKey

LMXB_CATALOGUE = ("fortin-lmxb", "2024")
HMXB_CATALOGUE = ("fortin-hmxb", "2023")
BLACKCAT_CATALOGUE = ("blackcat", "2016")


class Method(StrEnum):
    # The donor's radial-velocity curve gives K2.
    DYNAMICAL = "dynamical"
    # K2 from the correlation of the Hα line width with K2, and no
    # radial-velocity curve: "quasi-dynamical".
    LINE_WIDTH = "line width"


# A K2 from the Hα line width confirms nothing, though its authors say it
# does: such objects stay candidates.
CONFIRMING_METHODS = frozenset({Method.DYNAMICAL})


class Measurement(NamedTuple):
    reference: str
    method: Method = Method.DYNAMICAL
    # Solar masses.
    mass: Value | None = None
    low: float | None = None
    high: float | None = None
    compact: bool = True


class Inclination(NamedTuple):
    reference: str
    # Deg.
    value: Value | None = None
    low: float | None = None
    high: float | None = None


def says_black_hole(item: Measurement) -> bool | None:
    """True when `item` confirms a black hole, False when it disagrees with
    one, None when it tells neither. A lower limit under MIN_MASS tells
    nothing; a range disagrees when it reaches under MIN_MASS."""
    if not item.compact:
        return False
    least = item.mass.value if item.mass is not None else item.low
    if least is None:
        return None
    if least > MIN_MASS:
        return True if item.method in CONFIRMING_METHODS else None
    if item.mass is None and item.high is None:
        return None
    return False


REFERENCES: dict[str, Reference] = {
    "beer_2002": Reference(
        "Beer & Podsiadlowski 2002",
        "The quiescent light curve and evolutionary state of GRO J1655-40"
        " (MNRAS 331, 351)",
        "https://doi.org/10.1046/j.1365-8711.2002.05189.x",
    ),
    "casares_2004": Reference(
        "Casares et al. 2004",
        "Evidence for a black hole in the X-ray transient GS 1354-64 (=BW Cir)"
        " (ApJ 613, L133)",
        "https://doi.org/10.1086/425145",
    ),
    "casares_2014a": Reference(
        "Casares et al. 2014",
        "A Be-type star with a black hole companion",
        "https://doi.org/10.1038/nature12916",
    ),
    "casares_2014b": Reference(
        "Casares & Jonker 2014",
        "Mass measurements of stellar and intermediate-mass black holes"
        " (SSRv 183, 223)",
        "https://doi.org/10.1007/s11214-013-0030-6",
    ),
    "casares_2022": Reference(
        "Casares et al. 2022",
        "A correlation between Hα trough depth and inclination in quiescent"
        " X-ray transients: evidence for a low-mass black hole in GRO J0422+32"
        " (MNRAS 516, 2023)",
        "https://doi.org/10.1093/mnras/stac1881",
    ),
    "casares_2023": Reference(
        "Casares et al. 2023",
        "The orbital period, black hole mass and distance to the X-ray"
        " transient GRS 1716-249 (=N Oph 93) (MNRAS 526, 5209)",
        "https://doi.org/10.1093/mnras/stad3068",
    ),
    "filippenko_1999": Reference(
        "Filippenko et al. 1999",
        "A black hole in the X-ray Nova Velorum 1993 (PASP 111, 969)",
        "https://doi.org/10.1086/316413",
    ),
    "gelino_2003": Reference(
        "Gelino & Harrison 2003",
        "GRO J0422+32: the lowest mass black hole?",
        "https://doi.org/10.1086/379311",
    ),
    "gomez_2021": Reference(
        "Gomez & Grindlay 2021",
        "Optical analysis and modeling of HD96670, a new black hole X-ray"
        " binary candidate",
        "https://doi.org/10.3847/1538-4357/abf24c",
    ),
    "heida_2017": Reference(
        "Heida et al. 2017",
        "The mass function of GX 339-4 from spectroscopic observations of its"
        " donor star (ApJ 846, 132)",
        "https://doi.org/10.3847/1538-4357/aa85df",
    ),
    "hillwig_2008": Reference(
        "Hillwig & Gies 2008",
        "Spectroscopic observations of the mass donor star in SS 433",
        "https://doi.org/10.1086/587140",
    ),
    "hynes_2003": Reference(
        "Hynes et al. 2003",
        "Dynamical evidence for a black hole in GX 339-4",
        "https://doi.org/10.1086/368108",
    ),
    "janssens_2023": Reference(
        "Janssens et al. 2023",
        "MWC 656 is unlikely to contain a black hole",
        "https://doi.org/10.1051/0004-6361/202347318",
    ),
    "khargharia_2010": Reference(
        "Khargharia et al. 2010",
        "Near-infrared spectroscopy of low mass X-ray binaries: accretion disk"
        " contamination and compact object mass determination in V404 Cyg and"
        " Cen X-4 (ApJ 716, 1105)",
        "https://doi.org/10.1088/0004-637X/716/2/1105",
    ),
    "khargharia_2013": Reference(
        "Khargharia et al. 2013",
        "The mass of the black hole in XTE J1118+480 (AJ 145, 21)",
        "https://doi.org/10.1088/0004-6256/145/1/21",
    ),
    "kubota_2010": Reference(
        "Kubota et al. 2010",
        "Subaru and Gemini observations of SS 433: new constraint on the mass"
        " of the compact object",
        "https://doi.org/10.1088/0004-637X/709/2/1374",
    ),
    "macdonald_2014": Reference(
        "MacDonald et al. 2014",
        "The black hole binary V4641 Sagitarii: activity in quiescence and"
        " improved mass determinations (ApJ 784, 2)",
        "https://doi.org/10.1088/0004-637X/784/1/2",
    ),
    "mata_sanchez_2021": Reference(
        "Mata Sánchez et al. 2021",
        "Dynamical confirmation of a stellar-mass black hole in the transient"
        " X-ray dipping binary MAXI J1305-704 (MNRAS 506, 581)",
        "https://doi.org/10.1093/mnras/stab1714",
    ),
    "miller_jones_2021": Reference(
        "Miller-Jones et al. 2021",
        "Cygnus X-1 contains a 21-solar mass black hole - implications for"
        " massive star winds (Science 371, 1046)",
        "https://doi.org/10.1126/science.abb3363",
    ),
    "muller_horn_2026": Reference(
        "Müller-Horn et al. 2026",
        "Ultraviolet spectroscopy reveals a hot and luminous companion to the"
        " Be star+black hole candidate MWC 656 (A&A 708, A187)",
        "https://doi.org/10.1051/0004-6361/202557960",
    ),
    "naze_2025": Reference(
        "Nazé & Rauw 2025",
        "Another one (BH+OB pair) bites the dust (A&A 696, A84)",
        "https://doi.org/10.1051/0004-6361/202453493",
    ),
    "orosz_2003": Reference(
        "Orosz 2003",
        "Inventory of black hole binaries (IAU Symp. 212, 365)",
        "https://doi.org/10.1017/s0074180900212448",
    ),
    "orosz_2011": Reference(
        "Orosz et al. 2011",
        "An improved dynamical model for the microquasar XTE J1550-564 (ApJ 730, 75)",
        "https://doi.org/10.1088/0004-637X/730/2/75",
    ),
    "picchi_2020": Reference(
        "Picchi et al. 2020",
        "An optical spectroscopic and polarimetric study of the microquasar"
        " binary system SS 433 (A&A 640, A96)",
        "https://doi.org/10.1051/0004-6361/202037960",
    ),
    "reid_2014": Reference(
        "Reid et al. 2014",
        "A parallax distance to the microquasar GRS 1915+105 and a revised"
        " estimate of its black hole mass (ApJ 796, 2)",
        "https://doi.org/10.1088/0004-637X/796/1/2",
    ),
    "torres_2020": Reference(
        "Torres et al. 2020",
        "The binary mass ratio in the black hole transient MAXI J1820+070"
        " (ApJL 893, L37)",
        "https://doi.org/10.3847/2041-8213/ab863a",
    ),
    "torres_2021": Reference(
        "Torres et al. 2021",
        "Delimiting the black hole mass in the X-ray transient MAXI J1659-152"
        " with Hα spectroscopy (MNRAS 501, 2174)",
        "https://doi.org/10.1093/mnras/staa3786",
    ),
    "van_grunsven_2017": Reference(
        "van Grunsven et al. 2017",
        "The mass of the black hole in 1A 0620-00, revisiting the ellipsoidal"
        " light curve modeling (MNRAS 472, 1907)",
        "https://doi.org/10.1093/mnras/stx2071",
    ),
    "wu_2016": Reference(
        "Wu et al. 2016",
        "The mass of the black hole in the X-ray binary Nova Muscae 1991 (ApJ 825, 46)",
        "https://doi.org/10.3847/0004-637X/825/1/46",
    ),
    "yanes_rizo_2022": Reference(
        "Yanes-Rizo et al. 2022",
        "A refined dynamical mass for the black hole in the X-ray transient"
        " XTE J1859+226 (MNRAS 517, 1476)",
        "https://doi.org/10.1093/mnras/stac2719",
    ),
    "yanes_rizo_2024": Reference(
        "Yanes-Rizo et al. 2024",
        "Evidence for a black hole in the historical X-ray transient A 1524-61"
        " (=KY TrA) (MNRAS 527, 5949)",
        "https://doi.org/10.1093/mnras/stad3522",
    ),
}


def _lmxb(main_id: str) -> StarKey:
    return (*LMXB_CATALOGUE, main_id)


def _hmxb(main_id: str) -> StarKey:
    return (*HMXB_CATALOGUE, main_id)


MEASUREMENTS: dict[StarKey, tuple[Measurement, ...]] = {
    # GRO J0422+32: the Hα trough inclination puts it under 3 M☉.
    _lmxb("V* V518 Per"): (
        Measurement("gelino_2003", mass=Value(3.97, 0.95)),
        Measurement("casares_2022", mass=Value(2.7, 0.7, 0.5)),
    ),
    _lmxb("1A 0620-00"): (Measurement("van_grunsven_2017", mass=Value(5.86, 0.24)),),
    # GRS 1009-45: the mass function.
    _lmxb("V* MM Vel"): (Measurement("filippenko_1999", low=3.17),),
    _lmxb("V* KV UMa"): (Measurement("khargharia_2013", low=6.9, high=8.2),),
    _lmxb("V* GU Mus"): (Measurement("wu_2016", mass=Value(11.0, 2.1, 1.4)),),
    _lmxb("MAXI J1305-704"): (
        Measurement("mata_sanchez_2021", mass=Value(8.9, 1.6, 1.0)),
    ),
    # GS 1354-64: M1 sin³ i.
    _lmxb("V* BW Cir"): (Measurement("casares_2004", low=7.34),),
    _lmxb("V* KY TrA"): (
        Measurement("yanes_rizo_2024", Method.LINE_WIDTH, mass=Value(5.8, 3.0, 2.4)),
    ),
    _lmxb("V* IL Lup"): (Measurement("orosz_2003", low=8.45, high=10.39),),
    _lmxb("V* V381 Nor"): (Measurement("orosz_2011", mass=Value(9.1, 0.61)),),
    _lmxb("V* V1033 Sco"): (Measurement("beer_2002", mass=Value(5.4, 0.3)),),
    _lmxb("MAXI J1659-152"): (
        Measurement("torres_2021", Method.LINE_WIDTH, low=3.3, high=7.5),
    ),
    # GX 339-4: the Bowen-line mass function, then the donor's own lines.
    _lmxb("V* V821 Ara"): (
        Measurement("hynes_2003", low=5.8),
        Measurement("heida_2017", low=2.3, high=9.5),
    ),
    # H 1705-250 and GS 2000+251: the mass functions in the review's table.
    _lmxb("V* V2107 Oph"): (Measurement("casares_2014b", low=4.86),),
    _lmxb("V* QZ Vul"): (Measurement("casares_2014b", low=5.01),),
    _lmxb("V* V2293 Oph"): (
        Measurement("casares_2023", Method.LINE_WIDTH, mass=Value(6.4, 3.2, 2.0)),
    ),
    _lmxb("V* V4641 Sgr"): (Measurement("macdonald_2014", mass=Value(6.4, 0.6)),),
    _lmxb("MAXI J1820+070"): (
        Measurement("torres_2020", mass=Value(8.48, 0.79, 0.72)),
    ),
    _lmxb("V* V406 Vul"): (Measurement("yanes_rizo_2022", mass=Value(7.8, 1.9)),),
    _lmxb("Granat 1915+105"): (Measurement("reid_2014", mass=Value(12.4, 2.0, 1.8)),),
    _lmxb("V* V404 Cyg"): (Measurement("khargharia_2010", mass=Value(9.0, 0.2, 0.6)),),
    _hmxb("Cyg X-1"): (Measurement("miller_jones_2021", mass=Value(21.2, 2.2)),),
    # Heating of the donor lowers its masses.
    _hmxb("SS 433"): (
        Measurement("hillwig_2008", mass=Value(4.3, 0.8)),
        Measurement("picchi_2020", mass=Value(4.2, 0.4)),
        Measurement("kubota_2010", low=1.9, high=4.9),
    ),
    _hmxb("MWC 656"): (
        Measurement("casares_2014a", low=3.8, high=6.9),
        Measurement("janssens_2023", mass=Value(0.94, 0.34)),
        # A hot stripped star.
        Measurement("muller_horn_2026", mass=Value(1.48, 0.55, 0.46), compact=False),
    ),
    # Eclipses rule out a black hole: a stripped helium star, 4.5-4.8 M☉ for
    # inclinations of 90-70° with a giant primary.
    _hmxb("HD 96670"): (
        Measurement("gomez_2021", mass=Value(6.2, 0.9, 0.7)),
        Measurement("naze_2025", low=4.5, high=4.8, compact=False),
    ),
}

INCLINATIONS: dict[StarKey, Inclination] = {
    # GRO J0422+32: from the depth of the Hα trough, as the paper's mass.
    _lmxb("V* V518 Per"): Inclination("casares_2022", Value(55.6, 4.1)),
    # The eclipse limits, with the disk out to its 3:1 resonance radius.
    _lmxb("MAXI J1820+070"): Inclination("torres_2020", low=66.0, high=81.0),
    # The H-band light curve with the donor's share of the light.
    _lmxb("V* V404 Cyg"): Inclination("khargharia_2010", Value(67.0, 3.0, 1.0)),
}
