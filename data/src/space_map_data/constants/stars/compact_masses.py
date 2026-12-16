"""The masses of the compact objects of X-ray binaries, and the inclinations
of their orbits, read from papers.

An entry is one X-ray binary, keyed by the catalogue and Main_ID of its row
(`extrasolar.sources.xray_binaries`). MEASUREMENTS lists what each paper of
REFERENCES finds of the compact object: a mass with its 1σ errors (`mass`), a
range (`low` and `high`), or a lower limit (`low` alone, such as a mass
function or M sin³ i). `compact` is False where a paper shows that the
companion is a star. Its mass is then the star's. When the newest paper
finds a star, the binary has no compact object. `disputed` is True where a
paper shows that the earlier masses do not hold and gives no mass. The
binary then takes no older mass. `donor` is the donor's mass from the same
solution. The binary takes it only with that paper's mass, range or limit of
the compact object, so the two masses come from one solution.

`says_black_hole` is the rule. A measurement over MIN_MASS confirms a black
hole. A measurement under it, or a dispute, disagrees. An entry is here when
a paper gives a mass of the compact object, or disagrees with another
source's. Each entry lists its papers oldest first.

INCLINATIONS has the inclination of the orbit that a paper gives, in deg: a
value with its 1σ errors, or a range. It comes before the catalogues'.

DISTANCES has the distance of the binary that a paper gives, in kpc, with its
1σ errors, and its method (`DistanceMethod`). It replaces the catalogues'
distance. An entry is here when the catalogues disagree, or when they name no
method for a radio parallax. A binary with no distance of its own takes its
galaxy's at the commit (`galaxies.tree`). OTHER_STARS drops a catalogue's
distance that a paper shows to be another star's. OTHER_COUNTERPARTS drops a
Gaia counterpart that a paper shows to be another star. DONORS names the
donor where SIMBAD's object of the binary is a node of several stars.

The research behind MEASUREMENTS and INCLINATIONS is
space-map-cache/compact-objects/bh-confirmations.tsv (`inclination_deg` for
INCLINATIONS), with its notes: add an object or an inclination there, then its
entry here, citing the filed paper. The research behind DISTANCES is in the
section "X-ray placement and overrides" of
space-map-cache/compact-objects/HANDOFF-magellanic.md.
"""

from enum import StrEnum
from typing import NamedTuple

from space_map_data.constants.stars.binaries import Value
from space_map_data.constants.stars.black_holes import MIN_MASS
from space_map_data.constants.stars.literature import Reference, StarKey

LMXB_CATALOGUE = ("fortin-lmxb", "2024")
HMXB_CATALOGUE = ("fortin-hmxb", "2023")
BLACKCAT_CATALOGUE = ("blackcat", "2016")
WATCHDOG_CATALOGUE = ("watchdog", "2016")
PAPERS_CATALOGUE = ("xrb-papers", "2026")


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
    # Solar masses.
    donor: Value | None = None
    disputed: bool = False


class DistanceMethod(StrEnum):
    """The `distance_method` of a paper's distance."""

    # A VLBI parallax of the radio source.
    RADIO_PARALLAX = "parallax"
    # Any other method, such as the donor's magnitude or the jets' motions.
    PAPER = "independent"


class Distance(NamedTuple):
    # A key of REFERENCES or of `disk_axes.REFERENCES`.
    reference: str
    # kpc.
    value: Value
    method: DistanceMethod = DistanceMethod.PAPER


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
    if not item.compact or item.disputed:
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
    "atri_2020": Reference(
        "Atri et al. 2020",
        "A radio parallax to the black hole X-ray binary MAXI J1820+070"
        " (MNRAS 493, L81)",
        "https://doi.org/10.1093/mnrasl/slaa010",
    ),
    "bauer_2004": Reference(
        "Bauer & Brandt 2004",
        "Chandra and HST confirmation of the luminous and variable X-ray source"
        " IC 10 X-1 as a possible Wolf-Rayet, black-hole binary (ApJ 601, L67)",
        "https://doi.org/10.1086/380107",
    ),
    "beer_2002": Reference(
        "Beer & Podsiadlowski 2002",
        "The quiescent light curve and evolutionary state of GRO J1655-40"
        " (MNRAS 331, 351)",
        "https://doi.org/10.1046/j.1365-8711.2002.05189.x",
    ),
    "binder_2015": Reference(
        "Binder et al. 2015",
        "Energy-dependent orbital phases in NGC 300 X-1 (MNRAS 451, 4471)",
        "https://doi.org/10.1093/mnras/stv1305",
    ),
    "binder_2021": Reference(
        "Binder et al. 2021",
        "The Wolf-Rayet + Black Hole Binary NGC 300 X-1: What is the Mass of the"
        " Black Hole? (ApJ 910, 74)",
        "https://doi.org/10.3847/1538-4357/abe6a9",
    ),
    "bradshaw_1999": Reference(
        "Bradshaw et al. 1999",
        "High-resolution parallax measurements of Scorpius X-1 (ApJ 512, L121)",
        "https://doi.org/10.1086/311889",
    ),
    "casares_2009": Reference(
        "Casares et al. 2009",
        "Refined orbital solution and quiescent variability in the black hole"
        " transient GS 1354-64 (=BW Cir) (ApJS 181, 238)",
        "https://doi.org/10.1088/0067-0049/181/1/238",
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
    "crowther_2010": Reference(
        "Crowther et al. 2010",
        "NGC 300 X-1 is a Wolf-Rayet/black hole binary (MNRAS 403, L41)",
        "https://doi.org/10.1111/j.1745-3933.2010.00811.x",
    ),
    "deller_2012": Reference(
        "Deller et al. 2012",
        "A parallax distance and mass estimate for the transitional millisecond"
        " pulsar system J1023+0038 (ApJ 756, L25)",
        "https://doi.org/10.1088/2041-8205/756/2/L25",
    ),
    "filippenko_1999": Reference(
        "Filippenko et al. 1999",
        "A black hole in the X-ray Nova Velorum 1993 (PASP 111, 969)",
        "https://doi.org/10.1086/316413",
    ),
    "furst_2018": Reference(
        "Fürst et al. 2018",
        "A tale of two periods: determination of the orbital ephemeris of the"
        " super-Eddington pulsar NGC 7793 P13 (A&A 616, A186)",
        "https://doi.org/10.1051/0004-6361/201833292",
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
    "israel_2017": Reference(
        "Israel et al. 2017",
        "Discovery of a 0.42-s pulsar in the ultraluminous X-ray source NGC 7793"
        " P13 (MNRAS 466, L48)",
        "https://doi.org/10.1093/mnrasl/slw218",
    ),
    "janssens_2023": Reference(
        "Janssens et al. 2023",
        "MWC 656 is unlikely to contain a black hole",
        "https://doi.org/10.1051/0004-6361/202347318",
    ),
    "kennea_2019": Reference(
        "Kennea 2019",
        "Swift J1845.7-0037: comparison of X-ray and optical positions (ATel 13219)",
        "https://www.astronomerstelegram.org/?read=13219",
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
    "laycock_2015b": Reference(
        "Laycock, Maccarone & Christodoulou 2015",
        "Revisiting the dynamical case for a massive black hole in IC10 X-1"
        " (MNRAS 452, L31)",
        "https://doi.org/10.1093/mnrasl/slv082",
    ),
    "liu_2013": Reference(
        "Liu et al. 2013",
        "Puzzling accretion onto a black hole in the ultraluminous X-ray source"
        " M 101 ULX-1 (Nature 503, 500)",
        "https://doi.org/10.1038/nature12762",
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
    "mata_sanchez_2025": Reference(
        "Mata Sánchez et al. 2025",
        "Dynamical confirmation of a black hole in the X-ray transient"
        " Swift J1727.8-1613 (A&A 693, A129)",
        "https://doi.org/10.1051/0004-6361/202451960",
    ),
    "miller_jones_2009": Reference(
        "Miller-Jones et al. 2009",
        "The first accurate parallax distance to a black hole (ApJ 706, L230)",
        "https://doi.org/10.1088/0004-637X/706/2/L230",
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
    "orosz_2007": Reference(
        "Orosz et al. 2007",
        "A 15.65-solar-mass black hole in an eclipsing binary in the nearby"
        " spiral galaxy M 33 (Nature 449, 872)",
        "https://doi.org/10.1038/nature06218",
    ),
    "orosz_2009": Reference(
        "Orosz et al. 2009",
        "A new dynamical model for the black hole binary LMC X-1 (ApJ 697, 573)",
        "https://doi.org/10.1088/0004-637X/697/1/573",
    ),
    "orosz_2011": Reference(
        "Orosz et al. 2011",
        "An improved dynamical model for the microquasar XTE J1550-564 (ApJ 730, 75)",
        "https://doi.org/10.1088/0004-637X/730/2/75",
    ),
    "orosz_2014": Reference(
        "Orosz et al. 2014",
        "The mass of the black hole in LMC X-3 (ApJ 794, 154)",
        "https://doi.org/10.1088/0004-637X/794/2/154",
    ),
    "picchi_2020": Reference(
        "Picchi et al. 2020",
        "An optical spectroscopic and polarimetric study of the microquasar"
        " binary system SS 433 (A&A 640, A96)",
        "https://doi.org/10.1051/0004-6361/202037960",
    ),
    "prestwich_2007": Reference(
        "Prestwich et al. 2007",
        "The Orbital Period of the Wolf-Rayet Binary IC 10 X-1: Dynamic Evidence"
        " that the Compact Object Is a Black Hole (ApJ 669, L21)",
        "https://doi.org/10.1086/523755",
    ),
    "ramachandran_2022": Reference(
        "Ramachandran et al. 2022",
        "Phase-resolved spectroscopic analysis of the eclipsing black hole X-ray"
        " binary M33 X-7 (A&A 667, A77)",
        "https://doi.org/10.1051/0004-6361/202243683",
    ),
    "reid_2014": Reference(
        "Reid et al. 2014",
        "A parallax distance to the microquasar GRS 1915+105 and a revised"
        " estimate of its black hole mass (ApJ 796, 2)",
        "https://doi.org/10.1088/0004-637X/796/1/2",
    ),
    "reid_2023": Reference(
        "Reid & Miller-Jones 2023",
        "On the distances to the X-ray binaries Cygnus X-3 and GRS 1915+105"
        " (ApJ 959, 85)",
        "https://doi.org/10.3847/1538-4357/acfe0c",
    ),
    "rodriguez_2020": Reference(
        "Rodriguez et al. 2020",
        "GS 2000+25: the least luminous black hole X-ray binary (ApJ 889, 58)",
        "https://doi.org/10.3847/1538-4357/ab5db5",
    ),
    "russell_2022": Reference(
        "Russell et al. 2022",
        "Investigating the nature and properties of MAXI J1810-222 with radio"
        " and X-ray observations (MNRAS 513, 6196)",
        "https://doi.org/10.1093/mnras/stac1332",
    ),
    "silverman_2008": Reference(
        "Silverman & Filippenko 2008",
        "On IC 10 X-1, the Most Massive Known Stellar-Mass Black Hole (ApJ 678, L17)",
        "https://doi.org/10.1086/588096",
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
    "tremou_2018": Reference(
        "Tremou et al. 2018",
        "The MAVERIC survey: still no evidence for accreting intermediate-mass"
        " black holes in globular clusters (ApJ 862, 16)",
        "https://doi.org/10.3847/1538-4357/aac9b9",
    ),
    "van_den_berg_2024": Reference(
        "van den Berg et al. 2024",
        "Simultaneous Chandra and HST observations of the quiescent neutron-star"
        " low-mass X-ray binaries in 47 Tucanae (MNRAS 531, 1)",
        "https://doi.org/10.1093/mnras/stae1087",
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


def _watchdog(main_id: str) -> StarKey:
    return (*WATCHDOG_CATALOGUE, main_id)


def _paper(main_id: str) -> StarKey:
    return (*PAPERS_CATALOGUE, main_id)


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
    # GS 1354-64: from q and the absence of X-ray eclipses (i ≤ 79°).
    _lmxb("V* BW Cir"): (Measurement("casares_2009", low=7.6),),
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
    # LMC X-1 and LMC X-3.
    _watchdog("4U 0540-697"): (
        Measurement("orosz_2009", mass=Value(10.91, 1.41), donor=Value(31.79, 3.48)),
    ),
    _watchdog("4U 0538-641"): (
        Measurement("orosz_2014", mass=Value(6.98, 0.56), donor=Value(3.63, 0.57)),
    ),
    # The mass function with the jet's limit on the inclination, under 74°.
    (*BLACKCAT_CATALOGUE, "Swift J1727.8-1613"): (
        Measurement("mata_sanchez_2025", low=3.12),
    ),
    # The O-type donor's absorption lines. The later paper models the eclipse
    # with the donor's wind and a lower inclination.
    _paper("M33 X-7"): (
        Measurement("orosz_2007", mass=Value(15.65, 1.45), donor=Value(70.0, 6.9)),
        Measurement(
            "ramachandran_2022",
            mass=Value(11.4, 3.3, 1.7),
            donor=Value(38.0, 22.0, 10.0),
        ),
    ),
    # The radial velocities of the Wolf-Rayet donor's He II emission line,
    # which the later paper shows to trace the wind, not the star.
    _paper("IC 10 X-1"): (
        Measurement("prestwich_2007", low=23.0, high=34.0),
        Measurement("silverman_2008", low=23.1, donor=Value(17.0)),
        Measurement("laycock_2015b", disputed=True),
    ),
    # The He II emission line, then the C IV line of the Wolf-Rayet donor.
    _paper("NGC 300 X-1"): (
        Measurement(
            "crowther_2010", mass=Value(20.0, 4.0), donor=Value(26.0, 7.0, 5.0)
        ),
        Measurement("binder_2015", disputed=True),
        Measurement("binder_2021", mass=Value(17.0, 4.0), donor=Value(26.0)),
    ),
    # The mass function with the Wolf-Rayet donor's mass, 19 ± 1 M☉.
    _paper("M101 ULX-1"): (Measurement("liu_2013", low=4.6, donor=Value(19.0, 1.0)),),
}

INCLINATIONS: dict[StarKey, Inclination] = {
    # GRO J0422+32: from the depth of the Hα trough, as the paper's mass.
    _lmxb("V* V518 Per"): Inclination("casares_2022", Value(55.6, 4.1)),
    # The eclipse limits, with the disk out to its 3:1 resonance radius.
    _lmxb("MAXI J1820+070"): Inclination("torres_2020", low=66.0, high=81.0),
    # The H-band light curve with the donor's share of the light.
    _lmxb("V* V404 Cyg"): Inclination("khargharia_2010", Value(67.0, 3.0, 1.0)),
    # LMC X-1, and LMC X-3 from the model with X-ray heating, which its paper
    # adopts.
    _watchdog("4U 0540-697"): Inclination("orosz_2009", Value(36.38, 1.92)),
    _watchdog("4U 0538-641"): Inclination("orosz_2014", Value(69.24, 0.72)),
    # The eclipse's half-angle with the donor's radius, as the paper's mass.
    _paper("M33 X-7"): Inclination("ramachandran_2022", Value(65.0)),
    # The range for which the paper gives its mass.
    _paper("NGC 300 X-1"): Inclination("binder_2021", low=60.0, high=75.0),
}

DISTANCES: dict[StarKey, Distance] = {
    # VLBA parallaxes.
    _lmxb("MAXI J1820+070"): Distance(
        "atri_2020", Value(2.96, 0.33), DistanceMethod.RADIO_PARALLAX
    ),
    _lmxb("PSR J1023+0038"): Distance(
        "deller_2012", Value(1.368, 0.042, 0.039), DistanceMethod.RADIO_PARALLAX
    ),
    _lmxb("V* V404 Cyg"): Distance(
        "miller_jones_2009", Value(2.39, 0.14), DistanceMethod.RADIO_PARALLAX
    ),
    _hmxb("Cyg X-1"): Distance(
        "miller_jones_2021", Value(2.22, 0.18, 0.17), DistanceMethod.RADIO_PARALLAX
    ),
    _hmxb("Cyg X-3"): Distance(
        "reid_2023", Value(9.67, 0.53, 0.48), DistanceMethod.RADIO_PARALLAX
    ),
    # Sco X-1: 0.36 ± 0.04 mas.
    _lmxb("V* V818 Sco"): Distance(
        "bradshaw_1999", Value(2.8, 0.3), DistanceMethod.RADIO_PARALLAX
    ),
    # GRS 1915+105: the kinematic distance from its radial velocity and proper
    # motion. The statistical and systematic errors add in quadrature.
    _lmxb("Granat 1915+105"): Distance("reid_2023", Value(9.4, 1.0)),
    # H1743-322: the motions of its two X-ray jets.
    _lmxb("NAME XTE J17464-3213"): Distance("steiner_2012", Value(8.5, 0.8)),
    # GU Mus and V4641 Sgr: the donor's absolute V magnitude from its size in
    # the model of the binary, against its dereddened V.
    _lmxb("V* GU Mus"): Distance("wu_2016", Value(4.95, 0.69, 0.65)),
    _lmxb("V* V4641 Sgr"): Distance("macdonald_2014", Value(6.2, 0.7)),
    # KY TrA and V2293 Oph: the donor's absolute r magnitude from the orbital
    # period, against its quiescent r.
    _lmxb("V* KY TrA"): Distance("yanes_rizo_2024", Value(8.0, 0.9)),
    _lmxb("V* V2293 Oph"): Distance("casares_2023", Value(6.9, 1.1)),
    # GS 2000+25: the donor's K magnitude and size (Harlaftis et al. 1996), as
    # the paper adopts it after its own extinction and column checks.
    _lmxb("V* QZ Vul"): Distance("rodriguez_2020", Value(2.0, 0.6, 0.4)),
}

# A catalogue distance of another star, by the paper that shows it. The key is
# the catalogue and the first name of its row.
OTHER_STARS: dict[StarKey, str] = {
    # The Gaia distance of a star that the radio position excludes.
    (*BLACKCAT_CATALOGUE, "MAXI J1810-222"): "russell_2022",
}

# A binary whose Gaia DR3 counterpart in its catalogue is another star, by the
# paper that shows it. The key is the binary's (`xray_binaries.XrayBinary.key`).
OTHER_COUNTERPARTS: dict[StarKey, str] = {
    # 4U 1820-30: the HST and radio position is 4.6″ from the star, 0.43″ from
    # the centre of NGC 6624.
    _lmxb("X Sgr X-4"): "tremou_2018",
    # 47 Tuc W17: the counterpart is a blue NUV source. The star is the bright
    # neighbour 0.62″ away.
    _lmxb("GEN# +2.01040017"): "van_den_berg_2024",
}


class Donor(NamedTuple):
    reference: str
    # SIMBAD's main identifier of the donor.
    main_id: str


# The donor of a binary whose SIMBAD object is a node of several stars, by the
# paper that identifies it among them. The key is the binary's
# (`xray_binaries.XrayBinary.key`).
DONORS: dict[StarKey, Donor] = {
    # The HST counterpart is 0.23″ from the X-ray position.
    _paper("IC 10 X-1"): Donor("bauer_2004", "[MAC92] 17-A"),
    # The Swift position is 0.49″ from A and 1.68″ from B.
    _hmxb("Swift J1845.7-0037"): Donor("kennea_2019", "SWIFT J1845.7-0037A"),
}
