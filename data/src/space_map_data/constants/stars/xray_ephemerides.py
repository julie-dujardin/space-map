"""Published X-ray binary ephemerides with an identifiable phase zero.

Each value is the paper's own, not one that a later paper quotes. Epochs are
full Julian dates (an MJD written as its JD). The time scale is for the record
only, as HJD, BJD and JD differ by minutes. Periods are in days. The binary
takes the period as its orbital period, before the catalogue's
(`extrasolar.sources.xray_binaries`). The source notes are in
space-map-cache/compact-objects/xray-ephemerides.tsv.
"""

from enum import StrEnum
from typing import NamedTuple

from space_map_data.constants.stars.binaries import Value
from space_map_data.constants.stars.compact_masses import (
    BLACKCAT_CATALOGUE,
    HMXB_CATALOGUE,
    LMXB_CATALOGUE,
    PAPERS_CATALOGUE,
    WATCHDOG_CATALOGUE,
)
from space_map_data.constants.stars.literature import Reference, StarKey


class Event(StrEnum):
    """Donor inferior conjunction or maximum recession, a quarter cycle later
    on a circular orbit."""

    DONOR_IN_FRONT = "donor in front"
    DONOR_RECEDING = "donor receding"


class Ephemeris(NamedTuple):
    # A key of REFERENCES or of `compact_masses.REFERENCES`.
    reference: str
    epoch: Value
    time_scale: str
    event: Event
    period: Value
    # A secular term in days per cycle squared, for the linear model's error.
    quadratic: float = 0.0


REFERENCES: dict[str, Reference] = {
    "casares_2019": Reference(
        "Casares et al. 2019",
        "Accretion and outflow in V404 Cyg (MNRAS 488, 1356)",
        "https://doi.org/10.1093/mnras/stz1793",
    ),
    "cherepashchuk_2021": Reference(
        "Cherepashchuk et al. 2021",
        "Discovery of orbital eccentricity and evidence for orbital period"
        " increase of SS433 (MNRAS 507, L19)",
        "https://doi.org/10.1093/mnrasl/slab083",
    ),
    "gies_2008": Reference(
        "Gies et al. 2008",
        "Stellar Wind Variations during the X-Ray High and Low States of"
        " Cygnus X-1 (ApJ 678, 1237)",
        "https://doi.org/10.1086/586690",
    ),
    "gonzalez_hernandez_2014": Reference(
        "González Hernández et al. 2014",
        "Fast orbital decays of black hole X-ray binaries: XTE J1118+480 and"
        " A0620-00 (MNRAS 438, L21)",
        "https://doi.org/10.1093/mnrasl/slt150",
    ),
    "harlaftis_1996": Reference(
        "Harlaftis & Horne 1996",
        "The Mass Ratio and the Disk Image of the X-Ray Nova GS 2000+25"
        " (PASP 108, 762)",
        "https://doi.org/10.1086/133799",
    ),
    "harlaftis_1997": Reference(
        "Harlaftis et al. 1997",
        "A Doppler Map and Mass-Ratio Constraint for the Black-Hole X-Ray Nova"
        " Ophiuchi 1977 (AJ 114, 1170)",
        "https://doi.org/10.1086/118548",
    ),
    "laycock_2015a": Reference(
        "Laycock, Cappallo & Moro 2015",
        "Chandra and XMM monitoring of the black hole X-ray binary IC 10 X-1"
        " (MNRAS 446, 1399)",
        "https://doi.org/10.1093/mnras/stu2151",
    ),
    "orosz_1998": Reference(
        "Orosz et al. 1998",
        "Orbital Parameters for the Soft X-Ray Transient 4U 1543-47: Evidence"
        " for a Black Hole (ApJ 499, 375)",
        "https://doi.org/10.1086/305620",
    ),
    "orosz_2001": Reference(
        "Orosz et al. 2001",
        "A Black Hole in the Superluminal Source SAX J1819.3-2525 (V4641 Sgr)"
        " (ApJ 555, 489)",
        "https://doi.org/10.1086/321442",
    ),
    "orosz_bailyn_1997": Reference(
        "Orosz & Bailyn 1997",
        "Optical Observations of GRO J1655-40 in Quiescence. I. A Precise Mass"
        " for the Black Hole Primary (ApJ 477, 876)",
        "https://doi.org/10.1086/303741",
    ),
    "pietsch_2006": Reference(
        "Pietsch et al. 2006",
        "M33 X-7: ChASeM33 Reveals the First Eclipsing Black Hole X-Ray Binary"
        " (ApJ 646, 420)",
        "https://doi.org/10.1086/504704",
    ),
    "song_2010": Reference(
        "Song et al. 2010",
        "Variable O VI and N V emission from the X-ray binary LMC X-3: heating"
        " of the black hole companion (AJ 140, 794)",
        "https://doi.org/10.1088/0004-6256/140/3/794",
    ),
    "torres_2019": Reference(
        "Torres et al. 2019",
        "Dynamical Confirmation of a Black Hole in MAXI J1820+070 (ApJL 882, L21)",
        "https://doi.org/10.3847/2041-8213/ab39df",
    ),
    "webb_2000": Reference(
        "Webb et al. 2000",
        "A TiO study of the black hole binary GRO J0422+32 in a very low state"
        " (MNRAS 317, 528)",
        "https://doi.org/10.1046/j.1365-8711.2000.03608.x",
    ),
    "wu_2015": Reference(
        "Wu et al. 2015",
        "A Dynamical Study of the Black Hole X-Ray Binary Nova Muscae 1991"
        " (ApJ 806, 92)",
        "https://doi.org/10.1088/0004-637X/806/1/92",
    ),
}

IN_FRONT, RECEDING = Event.DONOR_IN_FRONT, Event.DONOR_RECEDING
MJD = 2400000.5


def _lmxb(main_id: str) -> StarKey:
    return (*LMXB_CATALOGUE, main_id)


def _hmxb(main_id: str) -> StarKey:
    return (*HMXB_CATALOGUE, main_id)


def _watchdog(main_id: str) -> StarKey:
    return (*WATCHDOG_CATALOGUE, main_id)


EPHEMERIDES: dict[StarKey, Ephemeris] = {
    # "Supergiant inferior conjunction", on the period of Brocksopp et al. 1999.
    _hmxb("Cyg X-1"): Ephemeris(
        "gies_2008",
        Value(2452872.788, 0.009),
        "HJD",
        IN_FRONT,
        Value(5.599829, 0.000016),
    ),
    # The donor eclipses the disk at the primary minimum.
    _hmxb("SS 433"): Ephemeris(
        "cherepashchuk_2021",
        Value(2451737.54, 0.04),
        "JD",
        IN_FRONT,
        Value(13.08246, 0.00005),
        6e-7,
    ),
    _lmxb("1A 0620-00"): Ephemeris(
        "gonzalez_hernandez_2014",
        Value(2446082.6671, 0.0005),
        "HJD",
        IN_FRONT,
        Value(0.32301415, 0.00000007),
        0.5 * 0.32301415 * -1.90e-11,
    ),
    _lmxb("MAXI J1305-704"): Ephemeris(
        "mata_sanchez_2021",
        Value(2457479.6705, 0.0013),
        "BJD",
        IN_FRONT,
        Value(0.394, 0.004),
    ),
    # "Closest approach of the donor star to the observer".
    _lmxb("MAXI J1820+070"): Ephemeris(
        "torres_2019",
        Value(2458540.043, 0.002),
        "HJD",
        IN_FRONT,
        Value(0.68549, 0.00001),
    ),
    # Its time scale is not printed.
    _lmxb("V* BW Cir"): Ephemeris(
        "casares_2004",
        Value(2453140.985, 0.013),
        "JD",
        IN_FRONT,
        Value(2.54448, 0.00015),
    ),
    _lmxb("V* GU Mus"): Ephemeris(
        "wu_2015",
        Value(2454946.90278, 0.00062),
        "HJD",
        RECEDING,
        Value(0.43260249, 0.00000009),
    ),
    _lmxb("V* IL Lup"): Ephemeris(
        "orosz_1998",
        Value(2450629.6329, 0.0083),
        "HJD",
        RECEDING,
        Value(1.123, 0.008),
    ),
    _lmxb("V* KV UMa"): Ephemeris(
        "gonzalez_hernandez_2014",
        Value(2451868.8921, 0.0002),
        "HJD",
        IN_FRONT,
        Value(0.16993404, 0.00000005),
        0.5 * 0.16993404 * -6.01e-11,
    ),
    # A light curve's: its deepest minimum is at phase 0.5, "the superior
    # conjunction of the companion".
    _lmxb("V* KY TrA"): Ephemeris(
        "yanes_rizo_2024",
        Value(2458614.628, 0.001),
        "HJD",
        IN_FRONT,
        Value(0.26, 0.01),
    ),
    # "Maximum redshifted velocity".
    _lmxb("V* MM Vel"): Ephemeris(
        "filippenko_1999",
        Value(2450835.0661, 0.0007),
        "HJD",
        RECEDING,
        Value(0.285206, 0.0000014),
    ),
    # Its fit V = γ + K sin(2π(t − T0)/P) rises through γ at T0.
    _lmxb("V* QZ Vul"): Ephemeris(
        "harlaftis_1996",
        Value(2449920.8555, 0.0006),
        "HJD",
        IN_FRONT,
        Value(0.3440915, 0.0000009),
    ),
    # Its phase 0.75 is "the secondary directly in front of the compact
    # object".
    _lmxb("V* V1033 Sco"): Ephemeris(
        "orosz_bailyn_1997",
        Value(2449839.0763, 0.0055),
        "HJD",
        RECEDING,
        Value(2.62157, 0.00015),
    ),
    _lmxb("V* V2107 Oph"): Ephemeris(
        "harlaftis_1997",
        Value(2450212.9800, 0.0092),
        "HJD",
        IN_FRONT,
        Value(0.5228, 0.0044),
    ),
    # A light curve's "tentative" zero phase, with no error: its deepest
    # minimum is at phase 0.5, the superior conjunction of the companion.
    _lmxb("V* V2293 Oph"): Ephemeris(
        "casares_2023",
        Value(2459365.963),
        "HJD",
        IN_FRONT,
        Value(0.278, 0.008),
    ),
    _lmxb("V* V381 Nor"): Ephemeris(
        "orosz_2011",
        Value(2452053.9306, 0.0039),
        "HJD",
        IN_FRONT,
        Value(1.5420333, 0.0000024),
    ),
    # The donor's velocity rises through γ at phase 0 (Fig. 5).
    _lmxb("V* V404 Cyg"): Ephemeris(
        "casares_2019",
        Value(2457200.514, 0.002),
        "HJD",
        IN_FRONT,
        Value(6.471170, 0.000002),
    ),
    _lmxb("V* V406 Vul"): Ephemeris(
        "yanes_rizo_2022",
        Value(2457957.593, 0.005),
        "HJD",
        IN_FRONT,
        Value(0.276, 0.003),
    ),
    _lmxb("V* V4641 Sgr"): Ephemeris(
        "orosz_2001",
        Value(2451442.523, 0.052),
        "HJD",
        RECEDING,
        Value(2.81678, 0.00056),
    ),
    _lmxb("V* V518 Per"): Ephemeris(
        "webb_2000",
        Value(2450274.4156, 0.0009),
        "HJD",
        IN_FRONT,
        Value(0.2121600, 0.0000002),
    ),
    # MJD 57529.397, with no heliocentric correction stated.
    _lmxb("V* V821 Ara"): Ephemeris(
        "heida_2017",
        Value(57529.397 + MJD, 0.003),
        "MJD",
        IN_FRONT,
        Value(1.7587, 0.0005),
    ),
    # LMC X-1: the adopted values of the paper's Table 3.
    _watchdog("4U 0540-697"): Ephemeris(
        "orosz_2009",
        Value(2453391.3436, 0.0080),
        "HJD",
        IN_FRONT,
        Value(3.90917, 0.00005),
    ),
    # LMC X-3: the ephemeris that Orosz et al. 2014 adopt.
    _watchdog("4U 0538-641"): Ephemeris(
        "song_2010",
        Value(2454454.9964, 0.0011),
        "HJD",
        IN_FRONT,
        Value(1.7048089, 0.0000011),
    ),
    # Its fit V = γ + K sin(2π(t − T0)/P) rises through γ at T0.
    (*BLACKCAT_CATALOGUE, "Swift J1727.8-1613"): Ephemeris(
        "mata_sanchez_2025",
        Value(2460464.5313, 0.0021),
        "HJD",
        IN_FRONT,
        Value(0.45016, 0.00004),
    ),
    # The middle of the X-ray eclipse.
    (*PAPERS_CATALOGUE, "M33 X-7"): Ephemeris(
        "pietsch_2006",
        Value(2453639.119, 0.005),
        "HJD",
        IN_FRONT,
        Value(3.453014, 0.000020),
    ),
    # The middle of the X-ray eclipse, MJD 54040.87, with no error.
    (*PAPERS_CATALOGUE, "IC 10 X-1"): Ephemeris(
        "laycock_2015a",
        Value(2454041.37),
        "TT",
        IN_FRONT,
        Value(1.45175, 0.00001),
    ),
    # The deepest point of the X-ray dip, MJD 57742.00701, where the black
    # hole is behind the Wolf-Rayet star's wind.
    (*PAPERS_CATALOGUE, "NGC 300 X-1"): Ephemeris(
        "binder_2021",
        Value(2457742.50701),
        "TT",
        IN_FRONT,
        Value(1.366338, 0.000013),
    ),
}
