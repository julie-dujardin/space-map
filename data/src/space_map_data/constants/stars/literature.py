"""Star values read from papers, where no catalogue here gives them well.

An entry is keyed by an id of the star that stays the same between ingests:
its Gaia DR3 id, else its HIP number, else its HD number, else its SIMBAD
oid. Our own IDs can change, so they are not keys. Each value cites one work
of REFERENCES by its key. The ingest gives the values to their column group
as the source `literature`, first in the order of that group. The star's
object entry cites the work beside the value. The white dwarfs of O'Brien et
al. 2024 join TEFFS, LOGGS and MASSES from their download
(`extrasolar/sources/literature.measured_tables`). A star of SYSTEM_AGES has
the age of its system in AGES, and its object entry cites both works.

MAGNITUDES holds the optical magnitudes of neutron stars that Gaia does not
see; Antoniadis et al. 2021 list the pulsars it does. None has a Gaia, HIP or
HD id, so each is keyed by the SIMBAD oid of its row in the SIMBAD pass.
SIMBAD resolves the ATNF name of six of the seven thermal neutron stars to
another object than their row: PSR J0720-3125 is oid 4500628, RX J0720.4-3125
is 980711. Each value keeps the band and the magnitude system that its paper
prints.
"""

from typing import NamedTuple

# (catalogue, release, catalogue id), as in the cross-ids of the registry.
type StarKey = tuple[str, str, str]


class Reference(NamedTuple):
    # Authors and year, as the star page names the work.
    short: str
    title: str
    url: str


class Distance(NamedTuple):
    # pc.
    value: float
    lower: float
    upper: float
    # A value of `distance_method`.
    method: str | None
    reference: str
    lower_percentile: float | None = None
    upper_percentile: float | None = None


class Radius(NamedTuple):
    # Nominal solar radii.
    value: float
    reference: str


class Measured(NamedTuple):
    """A value with its 1σ error, None where the paper gives none."""

    value: float
    error: float | None
    reference: str


class Bounds(NamedTuple):
    """A value with the lower and upper bound that the paper prints. A range
    has no value. A limit has one bound and no value."""

    value: float | None
    lower: float | None
    upper: float | None
    reference: str


VEGA = "Vega"
STMAG = "STMAG"
MAGNITUDE_SYSTEMS = frozenset({VEGA, STMAG})
# Wavelength (nm) of each band, only to rank it by its distance from V: the
# HST pivots (ACS/WFC; 50CCD is the clear STIS CCD) and the Johnson-Cousins
# effective wavelengths.
BANDS = {
    "50CCD": 585,
    "F475W": 475,
    "F606W": 592,
    "U": 365,
    "B": 445,
    "V": 551,
    "R": 658,
    "I": 806,
}


class Magnitude(NamedTuple):
    """An apparent magnitude with its 1σ error, None where the paper gives
    none. `system` is None where the paper names none."""

    value: float
    error: float | None
    band: str
    system: str | None
    reference: str


class MagnitudeRange(NamedTuple):
    """The brightest and the faintest detection of a variable source."""

    brightest: float
    faintest: float
    band: str
    system: str | None
    reference: str


REFERENCES: dict[str, Reference] = {
    "argyle_2015": Reference(
        "Argyle, Alzner & van Leeuwen 2015",
        "Micrometric measures and orbits of southern visual double stars (AN 336, 378)",
        "https://doi.org/10.1002/asna.201412166",
    ),
    "aerts_2010": Reference(
        "Aerts et al. 2010",
        "Periodic mass-loss episodes due to an oscillation mode with variable"
        " amplitude in the hot supergiant HD 50064 (A&A 517)",
        "https://doi.org/10.1051/0004-6361/201014124",
    ),
    "arroyo_torres_2013": Reference(
        "Arroyo-Torres et al. 2013",
        "The atmospheric structure and fundamental parameters of the red"
        " supergiants AH Sco, UY Sct, and KW Sgr (A&A 554, A76)",
        "https://doi.org/10.1051/0004-6361/201220920",
    ),
    "bond_2015": Reference(
        "Bond et al. 2015",
        "Hubble Space Telescope astrometry of the Procyon system (ApJ 813, 106)",
        "https://doi.org/10.1088/0004-637X/813/2/106",
    ),
    # CC BY 4.0.
    "obrien_2024": Reference(
        "O'Brien et al. 2024",
        "The 40 pc sample of white dwarfs from Gaia (MNRAS 527, 8687)",
        "https://doi.org/10.1093/mnras/stad3773",
    ),
    "baron_2012": Reference(
        "Baron et al. 2012",
        "Imaging the Algol triple system in the H band with the CHARA"
        " interferometer (ApJ 752, 20)",
        "https://doi.org/10.1088/0004-637X/752/1/20",
    ),
    "bartkevicius_2002": Reference(
        "Bartkevičius & Gudas 2002",
        "Kinematics of Hipparcos visual binaries. II. Stars with ground-based"
        " orbital solutions (Baltic Astron. 11, 153)",
        # Crossref and SIMBAD know no DOI for this volume.
        "https://ui.adsabs.harvard.edu/abs/2002BaltA..11..153B",
    ),
    "bond_2017": Reference(
        "Bond et al. 2017",
        "The Sirius System and its Astrophysical Puzzles: Hubble Space Telescope"
        " and Ground-Based Astrometry (ApJ 840, 70)",
        "https://doi.org/10.3847/1538-4357/aa6af8",
    ),
    # CC BY-NC 3.0 IGO.
    "gaia_dr2_2018": Reference(
        "Gaia Collaboration 2018",
        "Gaia DR2 (CDS I/345, 2018yCat.1345....0G)",
        "https://doi.org/10.26093/cds/vizier.1345",
    ),
    "haucke_2018": Reference(
        "Haucke et al. 2018",
        "Wind properties of variable B supergiants. Evidence of pulsations"
        " connected with mass-loss episodes (A&A 614, A91)",
        "https://doi.org/10.1051/0004-6361/201731678",
    ),
    "hernandez_2005": Reference(
        "Hernández et al. 2005",
        "Herbig Ae/Be stars in nearby OB associations (AJ 129, 856)",
        "https://doi.org/10.1086/426918",
    ),
    "kaltcheva_makarov_2007": Reference(
        "Kaltcheva & Makarov 2007",
        "The structure and the distance of Collinder 121 from Hipparcos and"
        " photometry: resolving the discrepancy (ApJ 667, L155)",
        "https://doi.org/10.1086/522495",
    ),
    "kuhn_2021": Reference(
        "Kuhn et al. 2021",
        "A high pitch angle structure in the Sagittarius Arm (A&A 651, L10)",
        "https://doi.org/10.1051/0004-6361/202141198",
    ),
    "maiz_apellaniz_2022": Reference(
        "Maíz Apellániz et al. 2022",
        "The Villafranca catalog of Galactic OB groups. II. From Gaia DR2 to EDR3"
        " and ten new systems with O stars (A&A 657, A131)",
        "https://doi.org/10.1051/0004-6361/202142364",
    ),
    "menshchikov_2002": Reference(
        "Men'shchikov et al. 2002",
        "Properties of the close binary and circumbinary torus of the Red"
        " Rectangle (A&A 393, 867)",
        "https://doi.org/10.1051/0004-6361:20020859",
    ),
    "negueruela_2022": Reference(
        "Negueruela et al. 2022",
        "Westerlund 1 under the light of Gaia EDR3: Distance, isolation, extent,"
        " and a hidden population (A&A 664, A146)",
        "https://doi.org/10.1051/0004-6361/202142985",
    ),
    "oplistilova_2025": Reference(
        "Oplištilová et al. 2025",
        "VLTI observations of Orion Belt stars. I. ε Orionis (A&A 704, A204)",
        "https://doi.org/10.1051/0004-6361/202556154",
    ),
    "ortiz_leon_2018": Reference(
        "Ortiz-León et al. 2018",
        "Gaia-DR2 confirms VLBA parallaxes in Ophiuchus, Serpens, and Aquila"
        " (ApJ 869, L33)",
        "https://doi.org/10.3847/2041-8213/aaf6ad",
    ),
    "smith_2006": Reference(
        "Smith 2006",
        "The Structure of the Homunculus. I. Shape and Latitude Dependence from"
        " H2 and [Fe II] Velocity Maps of η Carinae (ApJ 644, 1151)",
        "https://doi.org/10.1086/503766",
    ),
    "groenewegen_2012": Reference(
        "Groenewegen et al. 2012",
        "An independent distance estimate to CW Leonis (A&A 543, L8)",
        "https://doi.org/10.1051/0004-6361/201219604",
    ),
    "koposov_2020": Reference(
        "Koposov et al. 2020",
        "Discovery of a nearby 1700 km/s star ejected from the Milky Way by"
        " Sgr A* (MNRAS 491, 2465)",
        "https://doi.org/10.1093/mnras/stz3081",
    ),
    "xu_2018": Reference(
        "Xu et al. 2018",
        "The parallax of the red hypergiant VX Sgr with accurate tropospheric"
        " delay calibration (ApJ 859, 14)",
        "https://doi.org/10.3847/1538-4357/aabba6",
    ),
    "zhang_2012_nml_cyg": Reference(
        "Zhang et al. 2012",
        "The distance and size of the red hypergiant NML Cygni from VLBA and VLA"
        " astrometry (A&A 544, A42)",
        "https://doi.org/10.1051/0004-6361/201219587",
    ),
    "zhang_2012_vy_cma": Reference(
        "Zhang et al. 2012",
        "Distance and kinematics of the red hypergiant VY CMa: Very Long Baseline"
        " Array and Very Large Array astrometry (ApJ 744, 23)",
        "https://doi.org/10.1088/0004-637X/744/1/23",
    ),
    "tuthill_2008": Reference(
        "Tuthill et al. 2008",
        "The Prototype Colliding-Wind Pinwheel WR 104 (ApJ 675, 698)",
        "https://doi.org/10.1086/527286",
    ),
    "chesneau_2014": Reference(
        "Chesneau et al. 2014",
        "The yellow hypergiant HR 5171 A: resolving a massive interacting binary"
        " in the common envelope phase (A&A 563, A71)",
        "https://doi.org/10.1051/0004-6361/201322421",
    ),
    "clark_2012": Reference(
        "Clark et al. 2012",
        "On the nature of the galactic early-B hypergiants (A&A 541, A145)",
        "https://doi.org/10.1051/0004-6361/201117472",
    ),
    "groh_2009": Reference(
        "Groh et al. 2009",
        "Bona-fide, strong-variable Galactic luminous blue variable stars are"
        " fast rotators: detection of a high rotational velocity in HR Carinae"
        " (ApJ 705, L25)",
        "https://doi.org/10.1088/0004-637X/705/1/L25",
    ),
    "kasikov_2026": Reference(
        "Kasikov et al. 2026",
        "Painting a family portrait of the yellow super- and hypergiants in the"
        " Milky Way. I. Constraining the distances and luminosities (A&A 708)",
        "https://doi.org/10.1051/0004-6361/202558527",
    ),
    "levesque_2005": Reference(
        "Levesque et al. 2005",
        "The effective temperature scale of Galactic red supergiants: cool, but"
        " not as cool as we thought (ApJ 628, 973)",
        "https://doi.org/10.1086/430901",
    ),
    "mehner_2017": Reference(
        "Mehner et al. 2017",
        "Spectroscopic and photometric oscillatory envelope variability during"
        " the S Doradus outburst of the Luminous Blue Variable R71 (A&A 608, A124)",
        "https://doi.org/10.1051/0004-6361/201731829",
    ),
    "ritchie_2009": Reference(
        "Ritchie et al. 2009",
        "Spectroscopic monitoring of the Luminous Blue Variable Westerlund1-243"
        " from 2002 to 2009 (A&A 507, 1597)",
        "https://doi.org/10.1051/0004-6361/200912986",
    ),
    "wittkowski_2012": Reference(
        "Wittkowski et al. 2012",
        "Fundamental properties and atmospheric structure of the red supergiant"
        " VY Canis Majoris based on VLTI/AMBER spectro-interferometry (A&A 540, L12)",
        "https://doi.org/10.1051/0004-6361/201219126",
    ),
    "allende_prieto_lambert_1999": Reference(
        "Allende Prieto & Lambert 1999",
        "Fundamental parameters of nearby stars from the comparison with"
        " evolutionary calculations: masses, radii and effective temperatures"
        " (A&A 352, 555)",
        # The work has no DOI.
        "https://ui.adsabs.harvard.edu/abs/1999A%26A...352..555A",
    ),
    "baines_2018": Reference(
        "Baines et al. 2018",
        "Fundamental parameters of 87 stars from the Navy Precision Optical"
        " Interferometer (AJ 155, 30)",
        "https://doi.org/10.3847/1538-3881/aa9d8b",
    ),
    "bouchaud_2020": Reference(
        "Bouchaud et al. 2020",
        "A realistic two-dimensional model of Altair (A&A 633, A78)",
        "https://doi.org/10.1051/0004-6361/201936830",
    ),
    "cotton_2022": Reference(
        "Cotton et al. 2022",
        "Polarimetric detection of non-radial oscillation modes in the β Cephei"
        " star β Crucis (Nature Astronomy 6, 154)",
        "https://doi.org/10.1038/s41550-021-01531-9",
    ),
    "david_hillenbrand_2015": Reference(
        "David & Hillenbrand 2015",
        "The ages of early-type stars: Strömgren photometric methods calibrated,"
        " validated, tested, and applied to hosts and prospective hosts of"
        " directly imaged exoplanets (ApJ 804, 146)",
        "https://doi.org/10.1088/0004-637X/804/2/146",
    ),
    "domiciano_de_souza_2021": Reference(
        "Domiciano de Souza et al. 2021",
        "Refined fundamental parameters of Canopus from combined near-IR"
        " interferometry and spectral energy distribution (A&A 654, A19)",
        "https://doi.org/10.1051/0004-6361/202140478",
    ),
    "gardner_2021": Reference(
        "Gardner et al. 2021",
        "Establishing α Oph as a prototype rotator: precision orbit with new"
        " Keck, CHARA, and RV observations (ApJ 921, 41)",
        "https://doi.org/10.3847/1538-4357/ac1172",
    ),
    "howarth_van_leeuwen_2019": Reference(
        "Howarth & van Leeuwen 2019",
        "The distance, rotation, and physical parameters of ζ Pup (MNRAS 484, 5350)",
        "https://doi.org/10.1093/mnras/stz291",
    ),
    "joyce_2020": Reference(
        "Joyce et al. 2020",
        "Standing on the shoulders of giants: new mass and distance estimates for"
        " Betelgeuse through combined evolutionary, asteroseismic, and"
        " hydrodynamic simulations with MESA (ApJ 902, 63)",
        "https://doi.org/10.3847/1538-4357/abb8db",
    ),
    "kaplan_2003": Reference(
        "Kaplan et al. 2003",
        "The nearby neutron star RX J0720.4−3125 from radio to X-rays (ApJ 590, 1008)",
        "https://doi.org/10.1086/375052",
    ),
    "kaplan_2007": Reference(
        "Kaplan, van Kerkwijk & Anderson 2007",
        "The distance to the isolated neutron star RX J0720.4−3125 (ApJ 660, 1428)",
        "https://doi.org/10.1086/513309",
    ),
    "kaplan_2011": Reference(
        "Kaplan et al. 2011",
        "New optical/UV counterparts and the spectral energy distributions of"
        " nearby, thermally emitting, isolated neutron stars (ApJ 736, 117)",
        "https://doi.org/10.1088/0004-637X/736/2/117",
    ),
    "kervella_2022": Reference(
        "Kervella et al. 2022",
        "The binary system of the spinning-top Be star Achernar (A&A 667, A111)",
        "https://doi.org/10.1051/0004-6361/202244009",
    ),
    "kervella_arenou_thevenin_2022": Reference(
        "Kervella, Arenou & Thévenin 2022",
        "Stellar and substellar companions from Gaia EDR3. Proper-motion anomaly"
        " and resolved common proper-motion pairs (A&A 657, A7)",
        "https://doi.org/10.1051/0004-6361/202142146",
    ),
    "luck_2015": Reference(
        "Luck 2015",
        "Abundances in the local region. I. G and K giants (AJ 150, 88)",
        "https://doi.org/10.1088/0004-6256/150/3/88",
    ),
    "mazumdar_2006": Reference(
        "Mazumdar et al. 2006",
        "An asteroseismic study of the β Cephei star β Canis Majoris (A&A 459, 589)",
        "https://doi.org/10.1051/0004-6361:20064980",
    ),
    "mignani_2011": Reference(
        "Mignani 2011",
        "Optical, ultraviolet, and infrared observations of isolated neutron"
        " stars (Adv. Space Res. 47, 1281)",
        "https://doi.org/10.1016/j.asr.2009.12.011",
    ),
    "monnier_2012": Reference(
        "Monnier et al. 2012",
        "Resolving Vega and the inclination controversy with CHARA/MIRC (ApJL 761, L3)",
        "https://doi.org/10.1088/2041-8205/761/1/L3",
    ),
    "morel_2001": Reference(
        "Morel et al. 2001",
        "The ζ Herculis binary system revisited. Calibration and seismology"
        " (A&A 379, 245)",
        "https://doi.org/10.1051/0004-6361:20011336",
    ),
    "north_2007": Reference(
        "North et al. 2007",
        "γ2 Velorum: orbital solution and fundamental parameter determination"
        " with SUSI (MNRAS 377, 415)",
        "https://doi.org/10.1111/j.1365-2966.2007.11608.x",
    ),
    "ohnaka_2013": Reference(
        "Ohnaka et al. 2013",
        "High spectral resolution imaging of the dynamical atmosphere of the red"
        " supergiant Antares in the CO first overtone lines with VLTI/AMBER"
        " (A&A 555, A24)",
        "https://doi.org/10.1051/0004-6361/201321063",
    ),
    "olausen_kaspi_2014": Reference(
        "Olausen & Kaspi 2014",
        "The McGill Magnetar Catalog (ApJS 212, 6)",
        "https://doi.org/10.1088/0067-0049/212/1/6",
    ),
    "ramirez_allende_prieto_2011": Reference(
        "Ramírez & Allende Prieto 2011",
        "Fundamental parameters and chemical composition of Arcturus (ApJ 743, 135)",
        "https://doi.org/10.1088/0004-637X/743/2/135",
    ),
    "schiller_przybilla_2008": Reference(
        "Schiller & Przybilla 2008",
        "Quantitative spectroscopy of Deneb (A&A 479, 849)",
        "https://doi.org/10.1051/0004-6361:20078590",
    ),
    "soubiran_2024": Reference(
        "Soubiran et al. 2024",
        "Gaia FGK benchmark stars: fundamental Teff and log g of the third"
        " version (A&A 682, A145)",
        "https://doi.org/10.1051/0004-6361/202347136",
    ),
    "southworth_2007": Reference(
        "Southworth, Bruntt & Buzasi 2007",
        "Eclipsing binaries observed with the WIRE satellite. II. β Aurigae and"
        " non-linear limb darkening in light curves (A&A 467, 1215)",
        "https://doi.org/10.1051/0004-6361:20077184",
    ),
    "stock_2018": Reference(
        "Stock et al. 2018",
        "Precise radial velocities of giant stars. X. Bayesian stellar parameters"
        " and evolutionary stages for 372 giant stars from the Lick planet-search"
        " program (A&A 616, A33)",
        "https://doi.org/10.1051/0004-6361/201833111",
    ),
    "tango_2006": Reference(
        "Tango et al. 2006",
        "Orbital elements, masses and distance of λ Scorpii A and B determined"
        " with the Sydney University Stellar Interferometer and high-resolution"
        " spectroscopy (MNRAS 370, 884)",
        "https://doi.org/10.1111/j.1365-2966.2006.10526.x",
    ),
    "tetzlaff_2011": Reference(
        "Tetzlaff, Neuhäuser & Hohle 2011",
        "A catalogue of young runaway Hipparcos stars within 3 kpc from the Sun"
        " (MNRAS 410, 190)",
        "https://doi.org/10.1111/j.1365-2966.2010.17434.x",
    ),
    "tkachenko_2016": Reference(
        "Tkachenko et al. 2016",
        "Stellar modelling of Spica, a high-mass spectroscopic binary with a"
        " β Cep variable primary component (MNRAS 458, 1964)",
        "https://doi.org/10.1093/mnras/stw255",
    ),
    "pineda_2021": Reference(
        "Pineda et al. 2021",
        "The M-dwarf Ultraviolet Spectroscopic Sample. I. Determining Stellar"
        " Parameters for Field Stars (ApJ 918, 40)",
        "https://doi.org/10.3847/1538-4357/ac0aea",
    ),
    "tomkin_popper_1986": Reference(
        "Tomkin & Popper 1986",
        "Rediscussion of eclipsing binaries. XV. Alpha Coronae Borealis, a"
        " main-sequence system with components of types A and G (AJ 91, 1428)",
        "https://doi.org/10.1086/114121",
    ),
    # The works of AGES and SYSTEM_AGES.
    "anglada_escude_2014": Reference(
        "Anglada-Escudé et al. 2014",
        "Two planets around Kapteyn's star: a cold and a temperate super-Earth"
        " orbiting the nearest halo red dwarf (MNRAS 443, L89)",
        "https://doi.org/10.1093/mnrasl/slu076",
    ),
    "ausseloos_2006": Reference(
        "Ausseloos et al. 2006",
        "High-precision elements of double-lined spectroscopic binaries from combined"
        " interferometry and spectroscopy. Application to the β Cephei star β Centauri"
        " (A&A 455, 259)",
        "https://doi.org/10.1051/0004-6361:20064829",
    ),
    "baines_2012": Reference(
        "Baines et al. 2012",
        "The CHARA Array angular diameter of HR 8799 favors planetary masses for its"
        " imaged companions (ApJ 761, 57)",
        "https://doi.org/10.1088/0004-637X/761/1/57",
    ),
    "barnes_2009": Reference(
        "Barnes et al. 2009",
        "The HD 40307 planetary system: Super-Earths or mini-Neptunes? (ApJ 695, 1006)",
        "https://doi.org/10.1088/0004-637X/695/2/1006",
    ),
    "betrisey_2026": Reference(
        "Bétrisey et al. 2026",
        "Detailed study of HD 219134: A benchmark K dwarf with a compact planetary"
        " system (A&A 715, A224)",
        "https://doi.org/10.1051/0004-6361/202661326",
    ),
    "biddle_2014": Reference(
        "Biddle et al. 2014",
        "Warm ice giant GJ 3470b - II. Revised planetary and stellar parameters from"
        " optical to near-infrared transit photometry (MNRAS 443, 1810)",
        "https://doi.org/10.1093/mnras/stu1199",
    ),
    "bond_2017_40_eri": Reference(
        "Bond, Bergeron & Bédard 2017",
        "Astrophysical Implications of a New Dynamical Mass for the Nearby White Dwarf"
        " 40 Eridani B (ApJ 848, 16)",
        "https://doi.org/10.3847/1538-4357/aa8a63",
    ),
    "borucki_2013": Reference(
        "Borucki et al. 2013",
        "Kepler-62: A Five-Planet System with Planets of 1.4 and 1.6 Earth Radii in"
        " the Habitable Zone (Science 340, 587)",
        "https://doi.org/10.1126/science.1234702",
    ),
    "bourrier_2018": Reference(
        "Bourrier et al. 2018",
        "Orbital misalignment of the Neptune-mass exoplanet GJ 436b with the spin of"
        " its cool star (Nature 553, 477)",
        "https://doi.org/10.1038/nature24677",
    ),
    "bowens_rubin_2023": Reference(
        "Bowens-Rubin et al. 2023",
        "A Wolf 359 in Sheep's Clothing: Hunting for Substellar Companions in the"
        " Fifth-closest System Using Combined High-contrast Imaging and Radial"
        " Velocity Analysis (AJ 166, 260)",
        "https://doi.org/10.3847/1538-3881/ad03e5",
    ),
    "boyajian_2012": Reference(
        "Boyajian et al. 2012",
        "Stellar diameters and temperatures. I. Main-sequence A, F, and G stars (ApJ"
        " 746, 101)",
        "https://doi.org/10.1088/0004-637X/746/1/101",
    ),
    "brandao_2011": Reference(
        "Brandão et al. 2011",
        "Asteroseismic modelling of the solar-type subgiant star β Hydri (A&A 527,"
        " A37)",
        "https://doi.org/10.1051/0004-6361/201015370",
    ),
    "burgasser_mamajek_2017": Reference(
        "Burgasser & Mamajek 2017",
        "On the Age of the TRAPPIST-1 System (ApJ 845, 110)",
        "https://doi.org/10.3847/1538-4357/aa7fea",
    ),
    "burleigh_2008": Reference(
        "Burleigh et al. 2008",
        "The 'DODO' survey — I. Limits on ultra-cool substellar and planetary-mass"
        " companions to van Maanen's star (vMa 2) (MNRAS 386, L5)",
        "https://doi.org/10.1111/j.1745-3933.2008.00446.x",
    ),
    "campante_2015": Reference(
        "Campante et al. 2015",
        "An ancient extrasolar system with five sub-Earth-size planets (ApJ 799, 170)",
        "https://doi.org/10.1088/0004-637X/799/2/170",
    ),
    "chaplin_2020": Reference(
        "Chaplin et al. 2020",
        "Age dating of an early Milky Way merger via asteroseismology of the naked-eye"
        " star ν Indi (Nat. Astron. 4, 382)",
        "https://doi.org/10.1038/s41550-019-0975-9",
    ),
    "charbonneau_2009": Reference(
        "Charbonneau et al. 2009",
        "A super-Earth transiting a nearby low-mass star (Nature 462, 891)",
        "https://doi.org/10.1038/nature08679",
    ),
    "chen_2022": Reference(
        "Chen et al. 2022",
        "Precise Dynamical Masses of ε Indi Ba and Bb: Evidence of Slowed Cooling at"
        " the L/T Transition (AJ 163, 288)",
        "https://doi.org/10.3847/1538-3881/ac66d2",
    ),
    "cortes_zuleta_2025": Reference(
        "Cortés-Zuleta et al. 2025",
        "Gl 725A b: A potential super-Earth detected with SOPHIE and SPIRou in an M"
        " dwarf binary system at 3.5 pc (A&A 693, A164)",
        "https://doi.org/10.1051/0004-6361/202451646",
    ),
    "cowan_2002": Reference(
        "Cowan et al. 2002",
        "The chemical composition and age of the metal-poor halo star BD +17°3248 (ApJ"
        " 572, 861)",
        "https://doi.org/10.1086/340347",
    ),
    "curtis_2020": Reference(
        "Curtis et al. 2020",
        "When Do Stalled Stars Resume Spinning Down? Advancing Gyrochronology with"
        " Ruprecht 147 (ApJ 904, 140)",
        "https://doi.org/10.3847/1538-4357/abbf58",
    ),
    "del_burgo_2016": Reference(
        "del Burgo & Allende Prieto 2016",
        "Accurate parameters for HD 209458 and its planet from HST spectrophotometry"
        " (MNRAS 463, 1400)",
        "https://doi.org/10.1093/mnras/stw2005",
    ),
    "dittmann_2017": Reference(
        "Dittmann et al. 2017",
        "A temperate rocky super-Earth transiting a nearby cool star (Nature 544, 333)",
        "https://doi.org/10.1038/nature22055",
    ),
    "domiciano_de_souza_2018": Reference(
        "Domiciano de Souza et al. 2018",
        "The evolved fast rotator Sargas. Stellar parameters and evolutionary status"
        " from VLTI/PIONIER and VLT/UVES (A&A 619, A167)",
        "https://doi.org/10.1051/0004-6361/201833450",
    ),
    "dreizler_2020": Reference(
        "Dreizler et al. 2020",
        "RedDots: a temperate 1.5 Earth-mass planet candidate in a compact"
        " multiterrestrial planet system around GJ 1061 (MNRAS 493, 536)",
        "https://doi.org/10.1093/mnras/staa248",
    ),
    "drimmel_2021": Reference(
        "Drimmel et al. 2021",
        "A celestial matryoshka: dynamical and spectroscopic analysis of the Albireo"
        " system (MNRAS 502, 328)",
        "https://doi.org/10.1093/mnras/staa4038",
    ),
    "eggenberger_2008": Reference(
        "Eggenberger et al. 2008",
        "Analysis of 70 Ophiuchi AB including seismic constraints (A&A 482, 631)",
        "https://doi.org/10.1051/0004-6361:20078624",
    ),
    "eldridge_2009": Reference(
        "Eldridge 2009",
        "A new-age determination for γ2 Velorum from binary stellar evolution models"
        " (MNRAS 400, L20)",
        "https://doi.org/10.1111/j.1745-3933.2009.00753.x",
    ),
    "farr_2018": Reference(
        "Farr et al. 2018",
        "Aldebaran b's Temperate Past Uncovered in Planet Search Data (ApJ 865, L20)",
        "https://doi.org/10.3847/2041-8213/aadfde",
    ),
    "flores_2018": Reference(
        "Flores et al. 2018",
        "ζ1 + ζ2 Reticuli binary system: a puzzling chromospheric activity pattern"
        " (MNRAS 476, 2751)",
        "https://doi.org/10.1093/mnras/sty234",
    ),
    "fogtmann_schulz_2014": Reference(
        "Fogtmann-Schulz et al. 2014",
        "Accurate parameters of the oldest known rocky-exoplanet hosting system:"
        " Kepler-10 revisited (ApJ 781, 67)",
        "https://doi.org/10.1088/0004-637X/781/2/67",
    ),
    "fossati_2010": Reference(
        "Fossati et al. 2010",
        "A detailed spectropolarimetric analysis of the planet-hosting star WASP-12"
        " (ApJ 720, 872)",
        "https://doi.org/10.1088/0004-637X/720/1/872",
    ),
    "geballe_2001": Reference(
        "Geballe et al. 2001",
        "Infrared Observations and Modeling of One of the Coolest T Dwarfs: Gliese"
        " 570D (ApJ 556, 373)",
        "https://doi.org/10.1086/321575",
    ),
    "gilbert_2020": Reference(
        "Gilbert et al. 2020",
        "The First Habitable-zone Earth-sized Planet from TESS. I. Validation of the"
        " TOI-700 System (AJ 160, 116)",
        "https://doi.org/10.3847/1538-3881/aba4b2",
    ),
    "guenther_2014": Reference(
        "Guenther, Demarque & Gruberbauer 2014",
        "Modeling convective core overshoot and diffusion in Procyon constrained by"
        " asteroseismic data (ApJ 787, 164)",
        "https://doi.org/10.1088/0004-637X/787/2/164",
    ),
    "hill_2021": Reference(
        "Hill et al. 2021",
        "Asteroseismology of iota Draconis and Discovery of an Additional Long-period"
        " Companion (AJ 162, 211)",
        "https://doi.org/10.3847/1538-3881/ac1b31",
    ),
    "hon_2024": Reference(
        "Hon et al. 2024",
        "Asteroseismology of the Nearby K Dwarf σ Draconis Using the Keck Planet"
        " Finder and TESS (ApJ 975, 147)",
        "https://doi.org/10.3847/1538-4357/ad76a9",
    ),
    "huber_2022": Reference(
        "Huber et al. 2022",
        "A 20 Second Cadence View of Solar-type Stars and Their Planets with TESS:"
        " Asteroseismology of Solar Analogs and a Recharacterization of π Men c (AJ"
        " 163, 79)",
        "https://doi.org/10.3847/1538-3881/ac3000",
    ),
    "jenkins_2015": Reference(
        "Jenkins et al. 2015",
        "Discovery and validation of Kepler-452b: A 1.6 R⊕ super Earth exoplanet in"
        " the habitable zone of a G2 star (AJ 150, 56)",
        "https://doi.org/10.1088/0004-6256/150/2/56",
    ),
    "joyce_2018": Reference(
        "Joyce & Chaboyer 2018",
        "Classically and Asteroseismically Constrained 1D Stellar Evolution Models of"
        " α Centauri A and B Using Empirical Mixing Length Calibrations (ApJ 864, 99)",
        "https://doi.org/10.3847/1538-4357/aad464",
    ),
    "kane_2025": Reference(
        "Kane et al. 2025",
        "No Giant Planets in the Eta Cassiopeiae System: Dynamical Implications of a"
        " Wide Binary Companion (AJ 170, 270)",
        "https://doi.org/10.3847/1538-3881/ae089f",
    ),
    "kervella_2008": Reference(
        "Kervella et al. 2008",
        "The radii of the nearby K5V and K7V stars 61 Cygni A & B. CHARA/FLUOR"
        " interferometry and CESAM2k modeling (A&A 488, 667)",
        "https://doi.org/10.1051/0004-6361:200810080",
    ),
    "kervella_2017": Reference(
        "Kervella, Thévenin & Lovis 2017",
        "Proxima's orbit around α Centauri (A&A 598, L7)",
        "https://doi.org/10.1051/0004-6361/201629930",
    ),
    "knudstrup_2023": Reference(
        "Knudstrup et al. 2023",
        "Solar-like oscillations in γ Cephei A as seen through SONG and TESS (A&A 675,"
        " A197)",
        "https://doi.org/10.1051/0004-6361/202346707",
    ),
    "lee_2014": Reference(
        "Lee et al. 2014",
        "Planetary companions in K giants β Cancri, μ Leonis, and β Ursae Minoris (A&A"
        " 566, A67)",
        "https://doi.org/10.1051/0004-6361/201322608",
    ),
    "li_2019": Reference(
        "Li et al. 2019",
        "Asteroseismic modelling of the subgiant μ Herculis using SONG data: lifting"
        " the degeneracy between age and model input parameters (MNRAS 483, 780)",
        "https://doi.org/10.1093/mnras/sty3000",
    ),
    "lissauer_2011": Reference(
        "Lissauer et al. 2011",
        "A closely packed system of low-mass, low-density planets transiting Kepler-11"
        " (Nature 470, 53)",
        "https://doi.org/10.1038/nature09760",
    ),
    "lundkvist_2025": Reference(
        "Lundkvist et al. 2025",
        "Asteroseismic investigation of HD 140283: The Methuselah star (A&A 703, A232)",
        "https://doi.org/10.1051/0004-6361/202556292",
    ),
    "lyubimkov_2019": Reference(
        "Lyubimkov, Petrov & Poklad 2019",
        "Three Nearby K-Giants with Planets: Accurate Determination of Basic"
        " Parameters, Including an Analysis of Metallicity Based on Fe I Lines"
        " (Astrophysics 62, 338)",
        "https://doi.org/10.1007/s10511-019-09586-3",
    ),
    "mamajek_2012": Reference(
        "Mamajek 2012",
        "On the age and binarity of Fomalhaut (ApJ 754, L20)",
        "https://doi.org/10.1088/2041-8205/754/2/L20",
    ),
    "mamajek_2015": Reference(
        "Mamajek et al. 2015",
        "The closest known flyby of a star to the Solar System (ApJ 800, L17)",
        "https://doi.org/10.1088/2041-8205/800/1/l17",
    ),
    "mason_2017": Reference(
        "Mason, Hartkopf & Miles 2017",
        "Binary Star Orbits. V. The Nearby White Dwarf/Red Dwarf Pair 40 Eri BC (AJ"
        " 154, 200)",
        "https://doi.org/10.3847/1538-3881/aa803e",
    ),
    "metcalfe_2015": Reference(
        "Metcalfe, Creevey & Davies 2015",
        "Asteroseismic modeling of 16 Cyg A & B using the complete Kepler data set"
        " (ApJ 811, L37)",
        "https://doi.org/10.1088/2041-8205/811/2/L37",
    ),
    "mkrtichian_2008": Reference(
        "Mkrtichian et al. 2008",
        "The detection of the rich p-mode spectrum and asteroseismology of"
        " Przybylski's star (A&A 490, 1109)",
        "https://doi.org/10.1051/0004-6361:200809890",
    ),
    "moravveji_2013": Reference(
        "Moravveji et al. 2013",
        "The age and mass of the α Herculis triple-star system from a MESA grid of"
        " rotating stars with 1.3 ≤ M/M☉ ≤ 8.0 (AJ 146, 148)",
        "https://doi.org/10.1088/0004-6256/146/6/148",
    ),
    "ould_elhkim_2026": Reference(
        "Ould-Elhkim et al. 2026",
        "The SPIRou Legacy Survey. Detection of a nearby world orbiting in the"
        " habitable zone of Gl 725B achieved by correcting strong telluric"
        " contamination in near-infrared radial velocities with wapiti (A&A 705, A234)",
        "https://doi.org/10.1051/0004-6361/202555469",
    ),
    "paudel_2021": Reference(
        "Paudel et al. 2021",
        "Simultaneous Multiwavelength Flare Observations of EV Lacertae (ApJ 922, 31)",
        "https://doi.org/10.3847/1538-4357/ac1946",
    ),
    "pecaut_2012": Reference(
        "Pecaut, Mamajek & Bubar 2012",
        "A revised age for Upper Scorpius and the star formation history among the"
        " F-type members of the Scorpius-Centaurus OB association (ApJ 746, 154)",
        "https://doi.org/10.1088/0004-637X/746/2/154",
    ),
    "pillitteri_2016": Reference(
        "Pillitteri, Wolk & Megeath 2016",
        "A star-forming ring around κ Ori 250 pc from the Sun (ApJ 820, L28)",
        "https://doi.org/10.3847/2041-8205/820/2/L28",
    ),
    "pozuelos_2020": Reference(
        "Pozuelos et al. 2020",
        "GJ 273: on the formation, dynamical evolution, and habitability of a"
        " planetary system hosted by an M dwarf at 3.75 parsec (A&A 641, A23)",
        "https://doi.org/10.1051/0004-6361/202038047",
    ),
    "przybilla_2006": Reference(
        "Przybilla et al. 2006",
        "Quantitative spectroscopy of BA-type supergiants (A&A 445, 1099)",
        "https://doi.org/10.1051/0004-6361:20053832",
    ),
    "rappaport_2009": Reference(
        "Rappaport, Podsiadlowski & Horev 2009",
        "The past and future history of Regulus (ApJ 698, 666)",
        "https://doi.org/10.1088/0004-637X/698/1/666",
    ),
    "ribas_2018": Reference(
        "Ribas et al. 2018",
        "A candidate super-Earth planet orbiting near the snow line of Barnard's star"
        " (Nature 563, 365)",
        "https://doi.org/10.1038/s41586-018-0677-y",
    ),
    "sanghi_2026": Reference(
        "Sanghi et al. 2026",
        "Worlds Next Door. III. Indirect Evidence for Enhanced Atmospheric Metallicity"
        " and/or the Presence of Water Clouds in the Nearest Jupiter-analog ε Eri b"
        " (AJ 171, 225)",
        "https://doi.org/10.3847/1538-3881/ae4909",
    ),
    "takeda_2023": Reference(
        "Takeda 2023",
        "Spectroscopic comparative study of the red giant binary system gamma Leonis A"
        " and B (Ap&SS 368, 56)",
        "https://doi.org/10.1007/s10509-023-04214-1",
    ),
    "tang_gai_2011": Reference(
        "Tang & Gai 2011",
        "Asteroseismic modelling of the metal-poor star τ Ceti (A&A 526, A35)",
        "https://doi.org/10.1051/0004-6361/201014886",
    ),
    "torres_2015": Reference(
        "Torres et al. 2015",
        "Validation of 12 small Kepler transiting planets in the habitable zone (ApJ"
        " 800, 99)",
        "https://doi.org/10.1088/0004-637X/800/2/99",
    ),
    "torres_2015_capella": Reference(
        "Torres et al. 2015",
        "Capella (α Aurigae) revisited: New binary orbit, physical properties, and"
        " evolutionary state (ApJ 807, 26)",
        "https://doi.org/10.1088/0004-637X/807/1/26",
    ),
    "torres_2022": Reference(
        "Torres et al. 2022",
        "The Orbits and Dynamical Masses of the Castor System (ApJ 941, 8)",
        "https://doi.org/10.3847/1538-4357/ac9d8d",
    ),
    "von_braun_2011": Reference(
        "von Braun et al. 2011",
        "55 Cancri: Stellar astrophysical parameters, a planet in the habitable zone,"
        " and implications for the radius of a transiting super-Earth (ApJ 740, 49)",
        "https://doi.org/10.1088/0004-637X/740/1/49",
    ),
    "winn_2011": Reference(
        "Winn et al. 2011",
        "Spin-orbit alignment for the circumbinary planet host Kepler-16 A (ApJ 741,"
        " L1)",
        "https://doi.org/10.1088/2041-8205/741/1/L1",
    ),
    "zechmeister_2019": Reference(
        "Zechmeister et al. 2019",
        "The CARMENES search for exoplanets around M dwarfs. Two temperate Earth-mass"
        " planet candidates around Teegarden's Star (A&A 627, A49)",
        "https://doi.org/10.1051/0004-6361/201935460",
    ),
    "zhao_2009": Reference(
        "Zhao et al. 2009",
        "Imaging and modeling rapidly rotating stars: α Cephei and α Ophiuchi (ApJ"
        " 701, 209)",
        "https://doi.org/10.1088/0004-637X/701/1/209",
    ),
    "walter_2010": Reference(
        "Walter et al. 2010",
        "Revisiting the parallax of the isolated neutron star RX J185635−3754"
        " using HST/ACS imaging (ApJ 724, 669)",
        "https://doi.org/10.1088/0004-637X/724/1/669",
    ),
}

# The work of the death lines that the frontend draws on the pulsar P–Ṗ plot.
PULSAR_DEATH_LINES = Reference(
    "Chen & Ruderman 1993",
    "Pulsar death lines and death valley (ApJ 402, 264)",
    "https://doi.org/10.1086/172129",
)

SIRIUS_B: StarKey = ("gaia", "dr3", "2947050466531873024")
# No Gaia, HIP or HD id holds Procyon B alone.
PROCYON_B: StarKey = ("simbad", "oid", "988144")
RX_J0720: StarKey = ("simbad", "oid", "980711")
RX_J1856: StarKey = ("simbad", "oid", "2353316")

DISTANCES: dict[StarKey, Distance] = {
    # η Car. The H2 shape of the Homunculus and its age of 160 yr give
    # 2350 ± 50 pc (Sect. 4.1).
    ("gaia", "dr3", "5350358584482202880"): Distance(
        2350, 2300, 2400, "expansion", "smith_2006"
    ),
    # Alnilam (ε Ori). Gaia saturates on it; the paper takes the median
    # distance of Orion OB1b from Gaia DR3, 384 ± 8 pc (Sect. 2.5, Table 5),
    # and also tries 350 and 420 pc.
    ("hip", "2007", "26311"): Distance(
        384, 376, 392, "association", "oplistilova_2025"
    ),
    # Polis (μ Sgr). Gaia DR3 gives it no parallax. It is a member of Sgr OB1
    # (Humphreys 1978, Table 8), whose core M8 is at 1.22 kpc from Gaia EDR3
    # (Table D.1, 95% interval).
    ("gaia", "dr3", "4093933487636355968"): Distance(
        1220,
        1200,
        1230,
        "association",
        "kuhn_2021",
        lower_percentile=2.5,
        upper_percentile=97.5,
    ),
    # Aludra (η CMa). No work measures its distance; the paper adopts the
    # Hipparcos parallax of 1.64 ± 0.40 mas, under 5σ, as 609 ± 148 pc
    # (Table 2).
    ("gaia", "dr3", "5605797194566011520"): Distance(
        609, 461, 757, "parallax", "haucke_2018"
    ),
    # WR 104. Gaia flags its parallax as spurious. The dust spiral expands at
    # 0.28 mas/day at the wind's terminal speed of 1220 km/s, which gives
    # 2.6 ± 0.7 kpc; the error is mostly that of the wind speed (Sect. 3).
    ("gaia", "dr3", "4069167258796371712"): Distance(
        2600, 1900, 3300, "expansion", "tuthill_2008"
    ),
    # β Phe. Gaia and Hipparcos 2007 give the pair no good parallax; a Hipparcos
    # re-reduction with the orbital motion gives 17.93 ± 0.53 mas (Table 3).
    ("hip", "2007", "5165"): Distance(55.77, 54.17, 57.47, "parallax", "argyle_2015"),
    # Sirius A, and B through their shared distance. Gaia cannot measure A;
    # B's parallax, 374.49 ± 0.23 mas at a RUWE of 2.4, would outweigh A's
    # though it sits 3σ under the 378.9 ± 1.4 mas that the paper's masses
    # take, the weighted mean of the ground-based and Hipparcos parallaxes
    # (Table 5).
    ("hip", "2007", "32349"): Distance(2.6392, 2.6295, 2.6490, "parallax", "bond_2017"),
    # τ2 Cap. The only parallax over 5σ is the dynamical one, 3.72 ± 0.62 mas
    # (CDS J/BaltA/11/153, table 2, code DYN).
    ("hip", "2007", "101923"): Distance(
        268.8, 230.4, 322.6, "dynamical", "bartkevicius_2002"
    ),
    # HD 51925. The photometric uvbyβ distance of Kaltcheva 2000 (MNRAS 318,
    # 1023), repeated in Table 1 with a maximum error of 20%.
    ("hip", "2007", "33532"): Distance(
        539, 431, 647, "photometric", "kaltcheva_makarov_2007"
    ),
    # 15 Mon A. Its Hipparcos parallax, 3.55 ± 0.50 mas, is 2.5 times that of
    # the north core of NGC 2264, which holds it: 701 pc from Gaia EDR3
    # (Table A.2, Villafranca O-016 N; Fig. 6 shows 15 Mon Aa,Ab and B as
    # members).
    ("gaia", "dr3", "3326740865570982400"): Distance(
        701, 696, 707, "association", "maiz_apellaniz_2022"
    ),
    # HD 33546. A candidate member of Ori OB1a, at 335 ± 13 pc from Hipparcos
    # (Table 1).
    ("hip", "2007", "24127"): Distance(335, 322, 348, "association", "hernandez_2005"),
    # Flying Saucer. A region value: L1688, where the disk lies, is at
    # 138.4 ± 2.6 pc.
    ("gaia", "dr3", "6049103961995537664"): Distance(
        138.4, 135.8, 141.0, "association", "ortiz_leon_2018"
    ),
    # Red Rectangle. The model of the SED and the reddening gives D ≈ 710 pc,
    # ±10% (Table 1).
    ("hip", "2007", "30089"): Distance(710, 640, 780, "model", "menshchikov_2002"),
    # HD 184268. Gaia DR2 source 6768305615921978240 gives 2.4971 ± 0.072 mas.
    ("hip", "2007", "96274"): Distance(
        400.5, 389.2, 412.4, "parallax", "gaia_dr2_2018"
    ),
    # The red hypergiants below have no 5σ parallax from Gaia or Hipparcos;
    # their H2O masers give one by VLBI.
    # VY CMa: 0.83 ± 0.08 mas, 1.20 +0.13 −0.10 kpc. Its key is that of its
    # radius.
    ("hd", "1949", "58061"): Distance(
        1200, 1100, 1330, "parallax", "zhang_2012_vy_cma"
    ),
    # NML Cyg: 0.620 ± 0.047 mas, 1.61 +0.13 −0.11 kpc.
    ("gaia", "dr3", "2065235853217670656"): Distance(
        1610, 1500, 1740, "parallax", "zhang_2012_nml_cyg"
    ),
    # VX Sgr: 0.64 ± 0.04 mas, 1.56 +0.11 −0.10 kpc.
    ("hip", "2007", "88838"): Distance(1560, 1460, 1670, "parallax", "xu_2018"),
    # The group distances below are from Gaia EDR3 (Table A.2). The paper
    # lists each star in its group (Table 1 or A.3) though its own astrometry
    # is too poor to enter the group parallax.
    # τ CMa, the central system of NGC 2362 (Villafranca O-021).
    ("hip", "2007", "35415"): Distance(
        1227, 1211, 1244, "cluster", "maiz_apellaniz_2022"
    ),
    # HD 152234, in NGC 6231 (Villafranca O-022).
    ("hip", "2007", "82676"): Distance(
        1551, 1527, 1576, "cluster", "maiz_apellaniz_2022"
    ),
    # NGC 3603 (Villafranca O-001). Maíz Apellániz et al. 2020 (A&A 643, A138,
    # Table 1) list HST-A1 and HST-B as members. HIP 54948 is the cluster core
    # around A1.
    ("hip", "2007", "54948"): Distance(
        7130, 6630, 7720, "cluster", "maiz_apellaniz_2022"
    ),
    ("gaia", "dr3", "5337418019842027904"): Distance(
        7130, 6630, 7720, "cluster", "maiz_apellaniz_2022"
    ),
    # Westerlund 1, 4.23 +0.23 −0.21 kpc from the EDR3 parallaxes of its
    # kinematic members (Table 1, case C). The paper treats the LBV W243 and
    # the red supergiants W20, W26, W75 and W237 as members (Sect. 5–6).
    # Earlier works put the cluster between 2.6 and 5 kpc.
    ("gaia", "dr3", "5940105830990286208"): Distance(  # W243
        4230, 4020, 4460, "cluster", "negueruela_2022"
    ),
    ("gaia", "dr3", "5940106007092341120"): Distance(  # W20
        4230, 4020, 4460, "cluster", "negueruela_2022"
    ),
    ("gaia", "dr3", "5940106041452150272"): Distance(  # W26
        4230, 4020, 4460, "cluster", "negueruela_2022"
    ),
    ("gaia", "dr3", "5940199877892579584"): Distance(  # W75
        4230, 4020, 4460, "cluster", "negueruela_2022"
    ),
    ("gaia", "dr3", "5940105904023386752"): Distance(  # W237
        4230, 4020, 4460, "cluster", "negueruela_2022"
    ),
    # S5-HVS1. Isochrones fit to its spectrum and photometry give
    # log10(D/kpc) = 0.936 ± 0.015 (Table 2, model SP).
    ("gaia", "dr3", "6513109241989477504"): Distance(
        8630, 8340, 8930, "model", "koposov_2020"
    ),
    # CW Leo. The lag between the light of the star and that of its bow shock,
    # with a model of the shock's inclination, gives 123 ± 14 pc. It rests on
    # the working hypothesis that the shock varies with the star.
    ("gaia", "dr3", "614377930478412032"): Distance(
        123, 109, 137, "model", "groenewegen_2012"
    ),
    # HST parallaxes of two neutron stars. RX J0720.4−3125: 2.77 ± 0.89 mas.
    RX_J0720: Distance(360, 270, 530, "parallax", "kaplan_2007"),
    # RX J1856.5−3754: 8.18 ± 0.8 mas, with 0.1 mas more on the lower bound
    # for the parallax of the reference stars (Sect. 2.3).
    RX_J1856: Distance(123, 108, 134, "parallax", "walter_2010"),
}

# For the listed stars that JMDC cannot size: a dust shell at 8 µm for VY CMa,
# the three stars at once for Algol, and for the others no distance to take a
# diameter to: neither Hipparcos nor Gaia has a 5σ parallax of these supergiants.
RADII: dict[StarKey, Radius] = {
    # Algol A.
    ("hd", "1949", "19356"): Radius(2.73, "baron_2012"),
    ("hd", "1949", "62058"): Radius(245, "kasikov_2026"),  # R Pup
    # HR Car, at minimum, at the photosphere at 5 kpc.
    ("hd", "1949", "90177"): Radius(75, "groh_2009"),
    ("hd", "1949", "96918"): Radius(616, "kasikov_2026"),  # V382 Car
    ("hd", "1949", "100261"): Radius(403, "kasikov_2026"),  # o1 Cen
    ("hd", "1949", "101947"): Radius(222, "kasikov_2026"),  # V810 Cen
    # HR 5171 A, the whole of its contact binary's larger star.
    ("hd", "1949", "119796"): Radius(1315, "chesneau_2014"),
    ("hd", "1949", "152236"): Radius(103, "clark_2012"),  # ζ1 Sco, at 1.64 kpc.
    ("hd", "1949", "179821"): Radius(264, "kasikov_2026"),  # V1427 Aql
    ("hd", "1949", "212466"): Radius(902, "kasikov_2026"),  # RW Cep
    ("hd", "1949", "217476"): Radius(449, "kasikov_2026"),  # V509 Cas
    ("hd", "1949", "58061"): Radius(1420, "wittkowski_2012"),
    # From its luminosity and Teff at the distance of Cep OB2.
    ("hd", "1949", "206936"): Radius(1420, "levesque_2005"),
    # Anugu et al. 2024's diameter of 2.09 mas at the paper's own distance.
    ("hd", "1949", "224014"): Radius(628, "kasikov_2026"),
    # R71, quiescent, at the photosphere.
    ("hd", "1949", "269006"): Radius(107, "mehner_2017"),
    ("hd", "1949", "316496"): Radius(1009, "arroyo_torres_2013"),  # KW Sgr
    ("gaia", "dr3", "2067782734461462912"): Radius(246, "clark_2012"),  # Cyg OB2 #12
    # HD 50064, not in Hipparcos. Rough, from its Hα profile.
    ("gaia", "dr3", "3113547759973829120"): Radius(200, "aerts_2010"),
    ("gaia", "dr3", "2200195820289135104"): Radius(1520, "levesque_2005"),  # V354 Cep
    ("gaia", "dr3", "4152993273702130432"): Radius(
        1708, "arroyo_torres_2013"
    ),  # UY Sct
    # Westerlund 1-243, at the photosphere at 4.5 kpc.
    ("gaia", "dr3", "5940105830990286208"): Radius(450, "ritchie_2009"),
    ("gaia", "dr3", "6054569565614460800"): Radius(70, "clark_2012"),  # BP Cru
    # Sirius B, from its absolute flux (Sect. 8).
    SIRIUS_B: Radius(0.008098, "bond_2017"),
    # Procyon B. Provencal et al. 2002's radius at the paper's parallax (Sect. 8).
    PROCYON_B: Radius(0.01232, "bond_2015"),
}

# Teff (K), log g (cgs) and mass (M☉) of white dwarfs, which Gaia does not
# fit. A paper on the one star comes before the 40 pc sample.
TEFFS: dict[StarKey, Measured] = {
    # The fit to the HST STIS spectra (Sect. 8).
    SIRIUS_B: Measured(25369, 46, "bond_2017"),
    # The fit of Provencal et al. 2002, which the paper takes (Sect. 8).
    PROCYON_B: Measured(7740, 50, "bond_2015"),
}
LOGGS: dict[StarKey, Measured] = {
    # The fit to the spectra that gives its Teff (Sect. 8).
    SIRIUS_B: Measured(8.591, 0.016, "bond_2017"),
    # From the dynamical mass and the radius: the star has no Balmer lines
    # (Sect. 8).
    PROCYON_B: Measured(8.028, 0.023, "bond_2015"),
}
# Masses (M☉) of the white dwarfs above, and of bright stars that Gaia FLAME
# saturates on and that no other catalogue here gives a mass. Each value keeps
# the spread that the paper or its online table prints. A symmetric 1σ error
# is a Measured. Printed bounds, an asymmetric error and a range are a Bounds.
# A range goes in as its middle. A point that holds an unresolved pair takes the mass
# of its primary.
MASSES: dict[StarKey, Measured | Bounds] = {
    # Dynamical masses.
    SIRIUS_B: Measured(1.018, 0.011, "bond_2017"),
    PROCYON_B: Measured(0.592, 0.006, "bond_2015"),
    # Hassaleh.
    ("gaia", "dr3", "160886283751041408"): Bounds(5.23, 4.13, 5.44, "stock_2018"),
    # Schedar.
    ("gaia", "dr3", "418551920284673408"): Bounds(4.1, 3.65, 4.23, "stock_2018"),
    ("gaia", "dr3", "423018377034969216"): Measured(2.02, 0.03, "baines_2018"),  # Caph
    # Ruchbah.
    ("gaia", "dr3", "510204838759030144"): Bounds(
        2.06, 1.8, 2.2, "david_hillenbrand_2015"
    ),
    # Phecda.
    ("gaia", "dr3", "792588939773693568"): Bounds(
        2.27, 2.1, 2.4, "david_hillenbrand_2015"
    ),
    # Merak.
    ("gaia", "dr3", "856096765753549056"): Bounds(
        2.38, 2.2, 2.5, "david_hillenbrand_2015"
    ),
    # Alphecca.
    ("gaia", "dr3", "1222646935698492160"): Measured(2.58, 0.045, "tomkin_popper_1986"),
    # Muphrid.
    ("gaia", "dr3", "1244946371540479616"): Measured(1.559, 0.072, "soubiran_2024"),
    # Kornephoros.
    ("gaia", "dr3", "1297565458994346240"): Measured(2.91, 0.11, "baines_2018"),
    ("gaia", "dr3", "1312665361415345920"): Measured(1.45, 0.01, "morel_2001"),  # ζ Her
    # Rastaban.
    ("gaia", "dr3", "1415230383034813824"): Measured(6.3, 0.6, "tetzlaff_2011"),
    # Alkaid.
    ("gaia", "dr3", "1510374147844219904"): Bounds(
        5.65, 5.2, 6.0, "david_hillenbrand_2015"
    ),
    # Alioth.
    ("gaia", "dr3", "1576683529448755328"): Bounds(
        2.21, 2.1, 2.3, "david_hillenbrand_2015"
    ),
    ("gaia", "dr3", "2067518817314952576"): Measured(12, 0.1, "tetzlaff_2011"),  # Sadr
    # Alderamin.
    ("gaia", "dr3", "2193192137376175488"): Bounds(
        1.78, 1.6, 1.9, "david_hillenbrand_2015"
    ),
    # Markab.
    ("gaia", "dr3", "2816504901198512768"): Bounds(
        2.48, 2.3, 2.6, "david_hillenbrand_2015"
    ),
    # Phact.
    ("gaia", "dr3", "2900546759663847168"): Bounds(
        3.32, 3.2, 3.4, "david_hillenbrand_2015"
    ),
    # Nihal.
    ("gaia", "dr3", "2968097043228517120"): Measured(
        3.34, 0.17, "kervella_arenou_thevenin_2022"
    ),
    # Arneb.
    ("gaia", "dr3", "2971266110612490624"): Measured(12.2, 0.1, "tetzlaff_2011"),
    # Saiph.
    ("gaia", "dr3", "3011968416163350272"): Measured(15.5, 0.8, "tetzlaff_2011"),
    # Cursa.
    ("gaia", "dr3", "3211922645854328832"): Bounds(
        1.8, 1.7, 1.9, "david_hillenbrand_2015"
    ),
    ("gaia", "dr3", "3501215734352781440"): Measured(2.73, None, "luck_2015"),  # Kraz
    # Zosma.
    ("gaia", "dr3", "3990320597065899776"): Bounds(
        1.96, 1.8, 2.0, "david_hillenbrand_2015"
    ),
    # Kaus Media.
    ("gaia", "dr3", "4049506483413484672"): Measured(3.21, None, "luck_2015"),
    # Kaus Borealis.
    ("gaia", "dr3", "4076915349846977664"): Bounds(0.93, 0.85, 1.01, "stock_2018"),
    # UY Sct, the middle of the 7–10 that its place in the HR diagram gives.
    ("gaia", "dr3", "4152993273702130432"): Bounds(8.5, 7, 10, "arroyo_torres_2013"),
    # Tarazed.
    ("gaia", "dr3", "4302054339959905920"): Measured(3.51, 0.23, "baines_2018"),
    # ζ Oph.
    ("gaia", "dr3", "4337352305320149760"): Measured(19.8, 0.1, "tetzlaff_2011"),
    # Yed Prior.
    ("gaia", "dr3", "4357027756659697664"): Measured(
        1.59, 0.08, "kervella_arenou_thevenin_2022"
    ),
    # Unukalhai.
    ("gaia", "dr3", "4429785739602747392"): Measured(1.61, 0.12, "baines_2018"),
    # Cebalrai. Soubiran et al. 2024 give this giant two masses that differ twofold.
    ("gaia", "dr3", "4473334474604992384"): Measured(1.44, 0.16, "baines_2018"),
    # Rasalhague.
    ("gaia", "dr3", "4493746564376875520"): Measured(2.20, 0.06, "gardner_2021"),
    # β Hyi.
    ("gaia", "dr3", "4683897617110115200"): Measured(1.086, 0.036, "soubiran_2024"),
    # Ankaa.
    ("gaia", "dr3", "4993479684438433792"): Measured(
        2.79, 0.14, "kervella_arenou_thevenin_2022"
    ),
    # θ Car.
    ("gaia", "dr3", "5239828735016184448"): Measured(14.9, 0.4, "tetzlaff_2011"),
    # Aspidiske.
    ("gaia", "dr3", "5300300156538723328"): Measured(7.9, 0.2, "tetzlaff_2011"),
    # Markeb.
    ("gaia", "dr3", "5310393535853560576"): Measured(12.5, 0.4, "tetzlaff_2011"),
    # μ Vel.
    ("gaia", "dr3", "5361403934691772160"): Measured(
        1.51, 0.30, "kervella_arenou_thevenin_2022"
    ),
    # Naos.
    ("gaia", "dr3", "5534788672055388032"): Measured(
        25.3, 5.3, "howarth_van_leeuwen_2019"
    ),
    # π Pup.
    ("gaia", "dr3", "5589311357728452608"): Measured(11.7, 0.2, "tetzlaff_2011"),
    # Aludra.
    ("gaia", "dr3", "5605797194566011520"): Measured(19.2, 0.1, "tetzlaff_2011"),
    # Uridim.
    ("gaia", "dr3", "5905821894507108864"): Measured(10.1, 1.0, "tetzlaff_2011"),
    # κ Sco.
    ("gaia", "dr3", "5961206940987571200"): Measured(10.1, 0.1, "tetzlaff_2011"),
    # Larawag.
    ("gaia", "dr3", "6026152137856166912"): Measured(1.31, None, "luck_2015"),
    # Imai.
    ("gaia", "dr3", "6071060144089351808"): Measured(8.9, 0.1, "tetzlaff_2011"),
    # γ Cen.
    ("gaia", "dr3", "6127791439360208640"): Bounds(
        2.14, 2.0, 2.2, "david_hillenbrand_2015"
    ),
    # Kulou.
    ("gaia", "dr3", "6165699748417797504"): Bounds(
        2.14, 2.0, 2.2, "david_hillenbrand_2015"
    ),
    # Zubeneschamali.
    ("gaia", "dr3", "6319542659461082752"): Bounds(
        3.29, 3.1, 3.4, "david_hillenbrand_2015"
    ),
    # Alnair.
    ("gaia", "dr3", "6560604777055249536"): Bounds(
        3.8, 3.6, 4.0, "david_hillenbrand_2015"
    ),
    # Ascella.
    ("gaia", "dr3", "6760703042771435136"): Bounds(
        2.18, 2.0, 2.3, "david_hillenbrand_2015"
    ),
    # Alpheratz.
    ("hip", "2007", "677"): Bounds(3.62, 3.4, 3.8, "david_hillenbrand_2015"),
    ("hip", "2007", "3419"): Bounds(2.86, 2.73, 3.07, "stock_2018"),  # Diphda
    ("hip", "2007", "7588"): Measured(6.0, 0.6, "kervella_2022"),  # Achernar
    # Sheratan.
    ("hip", "2007", "8903"): Bounds(1.84, 1.7, 1.9, "david_hillenbrand_2015"),
    ("hip", "2007", "14135"): Measured(1.465, 0.109, "soubiran_2024"),  # Menkar
    ("hip", "2007", "15863"): Measured(7.5, 0.4, "tetzlaff_2011"),  # Mirfak
    ("hip", "2007", "25336"): Measured(8.6, 0.3, "tetzlaff_2011"),  # Bellatrix
    # Elnath.
    ("hip", "2007", "25428"): Bounds(3.48, 3.3, 3.6, "david_hillenbrand_2015"),
    ("hip", "2007", "26311"): Measured(28.4, 2.0, "oplistilova_2025"),  # Alnilam
    # Betelgeuse, the middle of its present-day 16.5–19.
    ("hip", "2007", "27989"): Bounds(17.8, 16.5, 19, "joyce_2020"),
    ("hip", "2007", "28360"): Measured(2.376, 0.027, "southworth_2007"),  # Menkalinan
    # Mahasim.
    ("hip", "2007", "28380"): Bounds(2.79, 2.6, 3.0, "david_hillenbrand_2015"),
    ("hip", "2007", "30324"): Measured(13.5, 0.5, "mazumdar_2006"),  # Mirzam
    # Canopus.
    ("hip", "2007", "30438"): Measured(9.64, 1.42, "domiciano_de_souza_2021"),
    # Alhena.
    ("hip", "2007", "31681"): Bounds(2.21, 2.0, 2.4, "david_hillenbrand_2015"),
    ("hip", "2007", "33579"): Measured(10.1, 1.0, "tetzlaff_2011"),  # Adhara
    ("hip", "2007", "34444"): Measured(12, 0.2, "tetzlaff_2011"),  # Wezen
    ("hip", "2007", "37279"): Measured(1.478, 0.012, "bond_2015"),  # Procyon
    # γ2 Vel. The point holds both stars, and the value is the O star's.
    ("hip", "2007", "39953"): Measured(28.5, 1.1, "north_2007"),
    ("hip", "2007", "41037"): Measured(9, 0.9, "tetzlaff_2011"),  # Avior
    ("hip", "2007", "44816"): Measured(8.5, 0.3, "tetzlaff_2011"),  # Suhail
    # Miaplacidus. The table rounds its error to 0.00.
    ("hip", "2007", "45238"): Measured(2.96, None, "allende_prieto_lambert_1999"),
    ("hip", "2007", "46390"): Bounds(2.4, 2.29, 2.63, "stock_2018"),  # Alphard
    ("hip", "2007", "50583"): Measured(1.63, None, "luck_2015"),  # Algieba
    # Denebola.
    ("hip", "2007", "57632"): Bounds(2.02, 1.9, 2.1, "david_hillenbrand_2015"),
    # Gienah.
    ("hip", "2007", "59803"): Bounds(2.91, 2.8, 3.0, "david_hillenbrand_2015"),
    ("hip", "2007", "62434"): Measured(14.5, 0.5, "cotton_2022"),  # Mimosa
    ("hip", "2007", "65474"): Measured(11.43, 1.15, "tkachenko_2016"),  # Spica
    ("hip", "2007", "66657"): Measured(11.7, 0.3, "tetzlaff_2011"),  # ε Cen
    ("hip", "2007", "68002"): Measured(7.8, 0.1, "tetzlaff_2011"),  # Leepwal
    # Menkent.
    ("hip", "2007", "68933"): Measured(1.48, 0.60, "allende_prieto_lambert_1999"),
    # Arcturus.
    ("hip", "2007", "69673"): Measured(1.08, 0.06, "ramirez_allende_prieto_2011"),
    ("hip", "2007", "71352"): Measured(12, 0.3, "tetzlaff_2011"),  # η Cen
    ("hip", "2007", "78401"): Measured(19.7, 0.1, "tetzlaff_2011"),  # Dschubba
    # Antares, the middle of its current 11–14.3.
    ("hip", "2007", "80763"): Bounds(12.7, 11, 14.3, "ohnaka_2013"),
    ("hip", "2007", "82273"): Measured(2.33, None, "luck_2015"),  # Atria
    # Sabik.
    ("hip", "2007", "84012"): Bounds(1.97, 1.9, 2.1, "david_hillenbrand_2015"),
    ("hip", "2007", "85696"): Measured(11.4, 0.5, "tetzlaff_2011"),  # Lesath
    ("hip", "2007", "85927"): Measured(10.4, 1.3, "tango_2006"),  # Shaula
    # Sargas.
    ("hip", "2007", "86228"): Measured(4.63, 0.01, "allende_prieto_lambert_1999"),
    ("hip", "2007", "87833"): Measured(1.791, 0.098, "soubiran_2024"),  # Eltanin
    # Kaus Australis.
    ("hip", "2007", "90185"): Measured(3.47, 0.06, "allende_prieto_lambert_1999"),
    # Vega, 2.15 +0.10 −0.15.
    ("hip", "2007", "91262"): Bounds(2.15, 2.00, 2.25, "monnier_2012"),
    # Nunki.
    ("hip", "2007", "92855"): Bounds(6.37, 6.0, 6.6, "david_hillenbrand_2015"),
    ("hip", "2007", "97649"): Measured(1.86, 0.03, "bouchaud_2020"),  # Altair
    # Peacock.
    ("hip", "2007", "100751"): Bounds(5.42, 5.1, 5.6, "david_hillenbrand_2015"),
    ("hip", "2007", "102098"): Measured(19, 4, "schiller_przybilla_2008"),  # Deneb
    ("hip", "2007", "107315"): Bounds(7.2, 7.00, 7.72, "stock_2018"),  # Enif
}

# Ages (Gyr) of stars that a paper dates. Each value keeps the spread that the
# paper prints: a symmetric error is a Measured, an asymmetric error is a
# Bounds, and a range or a limit is a Bounds with no value. A paper on the star
# comes before a catalogue of ages. A seismic, dynamical-mass or white-dwarf
# cooling age comes before an activity, rotation or isochrone age. The stars
# of a system that one paper dates have one age.
AGES: dict[StarKey, Measured | Bounds] = {
    ("hip", "2007", "71683"): Measured(5.3, 0.3, "joyce_2018"),  # α Cen A
    ("hip", "2007", "71681"): Measured(5.3, 0.3, "joyce_2018"),  # α Cen B
    # Proxima Centauri.
    ("gaia", "dr3", "5853498713190525696"): Measured(5.3, 0.3, "joyce_2018"),
    # Barnard's Star.
    ("gaia", "dr3", "4472832130942575872"): Bounds(None, 7, 10, "ribas_2018"),
    # Wolf 359. The range that the paper considers.
    ("gaia", "dr3", "3864972938605115520"): Bounds(None, 0.1, 1.5, "bowens_rubin_2023"),
    # Sirius A. The ages from the paper's two codes.
    ("hip", "2007", "32349"): Bounds(None, 0.237, 0.247, "bond_2017"),
    SIRIUS_B: Bounds(0.228, 0.220, 0.238, "bond_2017"),  # Sirius B
    ("gaia", "dr3", "5164707970261890560"): Measured(1.1, 0.1, "sanghi_2026"),  # ε Eri
    # 61 Cyg A.
    ("gaia", "dr3", "1872046609345556480"): Measured(6.0, 1.0, "kervella_2008"),
    # 61 Cyg B.
    ("gaia", "dr3", "1872046574983497216"): Measured(6.0, 1.0, "kervella_2008"),
    # Procyon A. The most probable range, with core overshoot.
    ("hip", "2007", "37279"): Bounds(None, 2.4, 2.8, "guenther_2014"),
    PROCYON_B: Bounds(None, 2.4, 2.8, "guenther_2014"),  # Procyon B
    # Struve 2398 A.
    ("gaia", "dr3", "2154880616774131840"): Measured(6.2, 2.3, "cortes_zuleta_2025"),
    # Struve 2398 B.
    ("gaia", "dr3", "2154880616774131712"): Measured(8.7, 2.1, "ould_elhkim_2026"),
    # ε Ind A.
    ("gaia", "dr3", "6412595290592307840"): Bounds(3.48, 2.45, 4.26, "chen_2022"),
    # τ Cet.
    ("gaia", "dr3", "2452378776434477184"): Bounds(None, 8, 10, "tang_gai_2011"),
    # GJ 1061.
    ("gaia", "dr3", "4848140361962951552"): Bounds(None, 7.0, None, "dreizler_2020"),
    # Luyten's Star.
    ("gaia", "dr3", "3139847906307949696"): Bounds(None, 8, None, "pozuelos_2020"),
    # Teegarden's Star. The paper's conclusion from activity, rotation, kinematics and
    # tracks.
    ("gaia", "dr3", "35227046884571776"): Bounds(None, 8, 10, "zechmeister_2019"),
    # Kapteyn's Star. The limit for a star of the halo.
    ("gaia", "dr3", "4810594479418041856"): Bounds(
        None, 10, None, "anglada_escude_2014"
    ),
    # van Maanen 2.
    ("gaia", "dr3", "2552928187080872832"): Measured(4.1, 1, "burleigh_2008"),
    # GJ 1214.
    ("gaia", "dr3", "4393265392168829056"): Bounds(None, 3, 10, "charbonneau_2009"),
    # GJ 436.
    ("gaia", "dr3", "4017860992519744384"): Bounds(None, 4, 8, "bourrier_2018"),
    ("gaia", "dr3", "654687847820642560"): Bounds(None, 1, 4, "biddle_2014"),  # GJ 3470
    # LHS 1140.
    ("gaia", "dr3", "2371032916186181760"): Bounds(None, 5, None, "dittmann_2017"),
    # TRAPPIST-1.
    ("gaia", "dr3", "2635476908753563008"): Measured(
        7.6, 2.2, "burgasser_mamajek_2017"
    ),
    # EV Lac.
    ("gaia", "dr3", "1934263333784036736"): Bounds(None, 0.125, 0.8, "paudel_2021"),
    # 40 Eri B. From its dynamical mass. The paper prints no error.
    ("gaia", "dr3", "3195919254111315712"): Measured(1.8, None, "bond_2017_40_eri"),
    # 40 Eri A.
    ("gaia", "dr3", "3195919528989223040"): Measured(1.8, None, "bond_2017_40_eri"),
    # 40 Eri C.
    ("gaia", "dr3", "3195919254111314816"): Measured(1.8, None, "bond_2017_40_eri"),
    # 70 Oph A. The range with the mixing length free, which holds the later activity ages.
    ("gaia", "dr3", "4468557611984384512"): Bounds(None, 2, 7, "eggenberger_2008"),
    # 70 Oph B.
    ("gaia", "dr3", "4468557611977674496"): Bounds(None, 2, 7, "eggenberger_2008"),
    # 36 Oph A.
    ("gaia", "dr3", "4109030160308320128"): Measured(2.2, 0.1, "curtis_2020"),
    # 36 Oph B.
    ("gaia", "dr3", "4109030160308317312"): Measured(2.2, 0.1, "curtis_2020"),
    # 36 Oph C.
    ("gaia", "dr3", "4109034455276324608"): Measured(2.2, 0.1, "curtis_2020"),
    # σ Dra. The random and systematic errors in quadrature.
    ("gaia", "dr3", "2261614264931057664"): Measured(4.54, 1.54, "hon_2024"),
    # η Cas A.
    ("gaia", "dr3", "425040000962559616"): Measured(5.4, 0.9, "boyajian_2012"),
    # η Cas B.
    ("gaia", "dr3", "425040000962497792"): Measured(5.4, 0.9, "boyajian_2012"),
    # β Hyi.
    ("gaia", "dr3", "4683897617110115200"): Measured(6.40, 0.56, "brandao_2011"),
    # μ Her A.
    ("gaia", "dr3", "4594497769766809216"): Bounds(7.55, 6.76, 8.51, "li_2019"),
    # Gl 570 A.
    ("gaia", "dr3", "6232511606838403968"): Bounds(None, 2, 5, "geballe_2001"),
    # HD 219134. The random and systematic errors in quadrature.
    ("gaia", "dr3", "2009481748875806976"): Measured(8.92, 0.91, "betrisey_2026"),
    # 55 Cnc A.
    ("gaia", "dr3", "704967037090946688"): Measured(10.2, 2.5, "von_braun_2011"),
    # TOI-700.
    ("gaia", "dr3", "5284517766615850752"): Bounds(None, 1.5, None, "gilbert_2020"),
    # Scholz's Star.
    ("gaia", "dr3", "3048443305671969152"): Bounds(None, 3, 10, "mamajek_2015"),
    # Canopus. The ages without and with rotation. The paper does not choose.
    ("hip", "2007", "30438"): Bounds(None, 0.024, 0.034, "domiciano_de_souza_2021"),
    # Arcturus.
    ("hip", "2007", "69673"): Bounds(7.1, 5.9, 8.6, "ramirez_allende_prieto_2011"),
    ("hip", "2007", "91262"): Bounds(0.700, 0.625, 0.850, "monnier_2012"),  # Vega
    # Capella. The range between the paper's two sets of models.
    ("hip", "2007", "24608"): Bounds(None, 0.590, 0.650, "torres_2015_capella"),
    ("hip", "2007", "24436"): Measured(0.008, 0.001, "przybilla_2006"),  # Rigel
    ("hip", "2007", "7588"): Measured(0.063, None, "kervella_2022"),  # Achernar
    # Betelgeuse. From the period ratio, as its mass in MASSES.
    ("hip", "2007", "27989"): Bounds(None, 0.007, 0.011, "joyce_2020"),
    ("hip", "2007", "68702"): Measured(0.0141, 0.0006, "ausseloos_2006"),  # Hadar
    ("hip", "2007", "97649"): Measured(0.1, None, "bouchaud_2020"),  # Altair
    ("hip", "2007", "80763"): Bounds(0.012, 0.011, 0.015, "pecaut_2012"),  # Antares
    ("hip", "2007", "65474"): Measured(0.0125, 0.001, "tkachenko_2016"),  # Spica
    ("hip", "2007", "37826"): Measured(0.8, 0.2, "lyubimkov_2019"),  # Pollux
    ("hip", "2007", "21421"): Bounds(6.4, 5.3, 7.8, "farr_2018"),  # Aldebaran
    # Fomalhaut. The mean age of the pair with TW PsA.
    ("hip", "2007", "113368"): Measured(0.440, 0.040, "mamajek_2012"),
    ("hip", "2007", "62434"): Measured(0.0113, 0.0016, "cotton_2022"),  # Mimosa
    # Regulus. The limit from the history of its close binary.
    ("hip", "2007", "49669"): Bounds(None, 1, None, "rappaport_2009"),
    ("hip", "2007", "36850"): Measured(0.290, None, "torres_2022"),  # Castor
    # Sargas.
    ("hip", "2007", "86228"): Measured(0.100, 0.015, "domiciano_de_souza_2018"),
    # Menkalinan.
    ("hip", "2007", "28360"): Bounds(None, 0.450, 0.500, "southworth_2007"),
    ("hip", "2007", "30324"): Measured(0.0124, 0.0007, "mazumdar_2006"),  # Mirzam
    ("hip", "2007", "50583"): Measured(1.75, 0.43, "takeda_2023"),  # Algieba
    # Rasalhague.
    ("gaia", "dr3", "4493746564376875520"): Measured(0.77, 0.03, "zhao_2009"),
    ("hip", "2007", "72607"): Measured(2.95, 1.03, "lee_2014"),  # Kochab
    # Saiph.
    ("gaia", "dr3", "3011968416163350272"): Bounds(
        None, 0.0065, 0.007, "pillitteri_2016"
    ),
    ("hip", "2007", "84345"): Bounds(None, 0.41, 1.25, "moravveji_2013"),  # Rasalgethi
    # Albireo A.
    ("gaia", "dr3", "2026116260337482112"): Measured(0.099, None, "drimmel_2021"),
    ("hip", "2007", "39953"): Measured(0.0055, 0.001, "eldridge_2009"),  # γ2 Vel
    # HD 140283.
    ("gaia", "dr3", "6268770373590148224"): Measured(14.2, 0.4, "lundkvist_2025"),
    # ν Ind. The random and systematic errors in quadrature.
    ("gaia", "dr3", "6382933589314905472"): Measured(11.0, 1.1, "chaplin_2020"),
    # 16 Cyg A.
    ("gaia", "dr3", "2135550755683405952"): Measured(7.0, 0.3, "metcalfe_2015"),
    # 16 Cyg B.
    ("gaia", "dr3", "2135550755683407232"): Measured(7.0, 0.3, "metcalfe_2015"),
    # HR 8799. For a star that still contracts to the main sequence.
    ("gaia", "dr3", "2832463659640297472"): Bounds(0.033, 0.0198, 0.040, "baines_2012"),
    # Kepler-444.
    ("gaia", "dr3", "2101486923385239808"): Measured(11.2, 1.0, "campante_2015"),
    # Kepler-452.
    ("gaia", "dr3", "2079597124345617280"): Measured(6, 2, "jenkins_2015"),
    # HD 209458.
    ("gaia", "dr3", "1779546757669063552"): Measured(3.5, 1.4, "del_burgo_2016"),
    # WASP-12.
    ("gaia", "dr3", "3435282862461427072"): Bounds(None, 1.0, 2.65, "fossati_2010"),
    # Kepler-16.
    ("gaia", "dr3", "2133476355197071616"): Bounds(None, 2, 4, "winn_2011"),
    # Kepler-186.
    ("gaia", "dr3", "2079000330051813504"): Measured(4.0, 0.6, "torres_2015"),
    ("gaia", "dr3", "2107001283431633408"): Measured(7, 4, "borucki_2013"),  # Kepler-62
    # Kepler-11.
    ("gaia", "dr3", "2076960598545789824"): Bounds(None, 6, 10, "lissauer_2011"),
    # Kepler-10.
    ("gaia", "dr3", "2132155017099178624"): Measured(
        10.41, 1.36, "fogtmann_schulz_2014"
    ),
    ("gaia", "dr3", "1614731957531452544"): Measured(2.65, 0.74, "hill_2021"),  # ι Dra
    # γ Cep A.
    ("gaia", "dr3", "2281778105594488192"): Bounds(5.7, 4.8, 6.5, "knudstrup_2023"),
    ("gaia", "dr3", "4623036865373793408"): Measured(3.8, 0.8, "huber_2022"),  # π Men
    # HD 40307.
    ("gaia", "dr3", "4758877919212831104"): Measured(6.1, 1.6, "barnes_2009"),
    # ζ1 Ret. The common age that the paper adopts for the pair.
    ("gaia", "dr3", "4722111590409480064"): Measured(4.5, 2.0, "flores_2018"),
    ("gaia", "dr3", "4722135642226902656"): Measured(4.5, 2.0, "flores_2018"),  # ζ2 Ret
    # BD+17 3248.
    ("gaia", "dr3", "4553184509407224576"): Measured(13.8, 4, "cowan_2002"),
    # Przybylski's Star.
    ("gaia", "dr3", "5372587514128271232"): Measured(1.5, 0.1, "mkrtichian_2008"),
    # Elnath.
    ("hip", "2007", "25428"): Bounds(0.038, 0.021, 0.101, "david_hillenbrand_2015"),
    # Alnair.
    ("gaia", "dr3", "6560604777055249536"): Bounds(
        0.065, 0.042, 0.109, "david_hillenbrand_2015"
    ),
    # Alioth.
    ("gaia", "dr3", "1576683529448755328"): Bounds(
        0.358, 0.266, 0.501, "david_hillenbrand_2015"
    ),
    # Alkaid.
    ("gaia", "dr3", "1510374147844219904"): Bounds(
        0.048, 0.044, 0.054, "david_hillenbrand_2015"
    ),
    # Alhena.
    ("hip", "2007", "31681"): Bounds(0.463, 0.403, 0.564, "david_hillenbrand_2015"),
    # Peacock.
    ("hip", "2007", "100751"): Bounds(0.029, 0.020, 0.050, "david_hillenbrand_2015"),
    # Nunki.
    ("hip", "2007", "92855"): Bounds(0.029, 0.023, 0.038, "david_hillenbrand_2015"),
    # Alpheratz.
    ("hip", "2007", "677"): Bounds(0.058, 0.034, 0.119, "david_hillenbrand_2015"),
    # Alphard. From the log age of the more probable stage.
    ("hip", "2007", "46390"): Bounds(0.813, 0.661, 0.955, "stock_2018"),
    # Diphda. From the log age of the more probable stage.
    ("hip", "2007", "3419"): Bounds(0.525, 0.398, 0.603, "stock_2018"),
}

# The stars that no paper dates, with the work that shows each is bound to the
# stars that its age in AGES dates.
SYSTEM_AGES: dict[StarKey, str] = {
    ("gaia", "dr3", "5853498713190525696"): "kervella_2017",  # Proxima Centauri
    PROCYON_B: "bond_2015",  # Procyon B
    ("gaia", "dr3", "3195919528989223040"): "mason_2017",  # 40 Eri A
    ("gaia", "dr3", "3195919254111314816"): "mason_2017",  # 40 Eri C
    ("gaia", "dr3", "425040000962497792"): "kane_2025",  # η Cas B
}

# Each comment names the star and its ATNF J name.
MAGNITUDES: dict[StarKey, tuple[Magnitude | MagnitudeRange, ...]] = {
    # Rotation-powered pulsars: the review's Table 1, which names no work per
    # value and gives no error or system.
    # Not B1133+16 (J1136+1551): a rounded "28", for only a candidate.
    ("simbad", "oid", "2993295"): (  # Vela, J0835-4510
        Magnitude(23.6, None, "V", None, "mignani_2011"),
    ),
    ("simbad", "oid", "18002861"): (  # Geminga, J0633+1746
        Magnitude(25.5, None, "V", None, "mignani_2011"),
    ),
    ("simbad", "oid", "938181"): (  # B0656+14, J0659+1414
        Magnitude(25.0, None, "V", None, "mignani_2011"),
    ),
    ("simbad", "oid", "3184885"): (  # B1055-52, J1057-5226
        Magnitude(24.9, None, "U", None, "mignani_2011"),
    ),
    ("simbad", "oid", "2723583"): (  # B1929+10, J1932+1059
        Magnitude(25.6, None, "U", None, "mignani_2011"),
    ),
    ("simbad", "oid", "1658587"): (  # B0950+08, J0953+0755
        Magnitude(27.1, None, "V", None, "mignani_2011"),
    ),
    ("simbad", "oid", "1306034"): (  # J0108-1431
        Magnitude(26.4, None, "U", None, "mignani_2011"),
    ),
    ("simbad", "oid", "3411475"): (  # B1509-58, J1513-5908
        Magnitude(25.7, None, "R", None, "mignani_2011"),
    ),
    # The thermal neutron stars, from HST unless named.
    RX_J0720: (  # J0720-3125
        Magnitude(26.68, 0.10, "50CCD", STMAG, "kaplan_2003"),
        Magnitude(26.51, 0.04, "F475W", VEGA, "kaplan_2007"),
        # Keck LRIS: B and R.
        Magnitude(26.62, 0.17, "B", VEGA, "kaplan_2007"),
        Magnitude(27.0, 0.4, "R", VEGA, "kaplan_2007"),
    ),
    RX_J1856: (  # J1856-3754
        Magnitude(25.36, 0.15, "F475W", None, "walter_2010"),
    ),
    ("simbad", "oid", "2999072"): (  # RX J0420.0-5022, J0420-5022
        Magnitude(27.85, 0.25, "F475W", STMAG, "kaplan_2011"),
    ),
    ("simbad", "oid", "2961675"): (  # RX J0806.4-4123, J0806-4123
        Magnitude(27.92, 0.22, "F475W", STMAG, "kaplan_2011"),
    ),
    ("simbad", "oid", "2104743"): (  # RX J1308.6+2127, J1308+2127
        Magnitude(27.97, 0.25, "F475W", STMAG, "kaplan_2011"),
    ),
    ("simbad", "oid", "2858812"): (  # RX J1605.3+3249, J1605+3249
        Magnitude(27.26, 0.07, "F606W", STMAG, "kaplan_2011"),
        Magnitude(26.61, 0.09, "F475W", STMAG, "kaplan_2011"),
    ),
    ("simbad", "oid", "1410054"): (  # RX J2143.0+0654, J2143+0654
        Magnitude(26.31, 0.05, "F475W", STMAG, "kaplan_2011"),
    ),
    # Magnetars: the range of the catalogue's Table 4. It files a filter
    # under the nearest standard band, unconverted.
    ("simbad", "oid", "168562"): (  # 4U 0142+61, J0146+6145
        MagnitudeRange(23.4, 24.0, "I", None, "olausen_kaspi_2014"),
        MagnitudeRange(24.9, 25.6, "R", None, "olausen_kaspi_2014"),
        MagnitudeRange(25.3, 26.1, "V", None, "olausen_kaspi_2014"),
        MagnitudeRange(27.2, 28.1, "B", None, "olausen_kaspi_2014"),
    ),
    ("simbad", "oid", "259785"): (  # SGR 0501+4516, J0501+4516
        MagnitudeRange(23.3, 24.4, "I", None, "olausen_kaspi_2014"),
    ),
}
