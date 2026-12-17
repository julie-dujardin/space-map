"""The citations of the orbits, the held stars and the disks in the System
tiles, of the masses of the central black holes, and of the mass, the
radius and the surface temperature of a pulsar's neutron star.

An item of the System `references` or of the Black-hole mass
`mass_reference` names a source and a key in it (`tables.REFERENCE`). The
tiles serve each item as a CITATION: the source and the key, and the work as
a page names it, where the constants give it: `short` (the authors and the
year), `title` (with the journal) and `url` (a DOI or an ADS page). A page
shows `short` and `title`, else the key, and links them to `url`. The keys
by source:

- literature and the X-ray binary catalogues: a key of the paper tables
  (`binaries.REFERENCES`, `compact_masses.REFERENCES`,
  `disk_axes.REFERENCES`, `literature.REFERENCES`,
  `xray_ephemerides.REFERENCES`). Fortin's reference of a distance is a
  bibcode, linked to its ADS page;
- magellanic-clouds: the key of the paper of a Cloud's distance
  (`sources.distances.REFERENCES`);
- gaia-dr4-orbits: a Gaia DR4 solution id, cited as the Gaia DR4 release;
- sbx: a bibcode, linked to its ADS page;
- msc: the note of an MSC orbit. A bibcode in the note links to its ADS page,
  and the note of an orbit the MSC took from Gaia DR3 ("NSS SB1", "DR3 AORB")
  cites the Gaia DR3 orbits;
- orb6: a WDS reference code ("Msn2023"). Its work is not in the downloads,
  so it has no citation;
- atnf-psrcat: the ATNF reference code of a timing orbit's inclination
  ("rbs+24"). It has no citation either;
- black-hole-literature: a key of `constants.galaxies.black_holes.REFERENCES`;
- van-den-bosch-2016 and agn-black-hole-mass-database: a bibcode, linked to
  its ADS page;
- ioffe-cooling-neutron-stars: the ADS bibcodes of a temperature's papers,
  linked to the first one's ADS page. With none, the work is the table's
  paper (CATALOGUE_WORKS);
- freire-ns-masses and mcgill-magnetars: the work is the catalogue
  (CATALOGUE_WORKS). McGill's key is its code of the paper ("rni+07").
"""

import re
from urllib.parse import quote

import pyarrow as pa

from space_map_data.constants.galaxies import black_holes
from space_map_data.constants.stars import (
    binaries,
    compact_masses,
    disk_axes,
    literature,
    nicer,
    xray_ephemerides,
)
from space_map_data.constants.stars.literature import Reference
from space_map_data.extrasolar.sources import distances
from space_map_data.extrasolar.sources.distances import MAGELLANIC_CLOUDS
from space_map_data.extrasolar.systems.nodes import GAIA_ORBITS
from space_map_data.extrasolar.systems.orbits import LITERATURE, MSC, SBX
from space_map_data.extrasolar.tables import (
    AGN_BLACK_HOLE_MASSES,
    BLACK_HOLE_LITERATURE,
    FREIRE_NS_MASSES,
    IOFFE_COOLING,
    MCGILL_MAGNETARS,
    VAN_DEN_BOSCH_2016,
    X_RAY_BINARIES,
)

CITATION = pa.struct(
    [
        pa.field("source", pa.string()),
        pa.field("reference", pa.string()),
        pa.field("short", pa.string()),
        pa.field("title", pa.string()),
        pa.field("url", pa.string()),
    ]
)
CITED = ("short", "title", "url")
PAPERS: dict[str, Reference] = {
    **literature.REFERENCES,
    **binaries.REFERENCES,
    **compact_masses.REFERENCES,
    **disk_axes.REFERENCES,
    **xray_ephemerides.REFERENCES,
    **distances.REFERENCES,
    **nicer.REFERENCES,
}
# The work of a catalogue whose key names no paper of the constants.
CATALOGUE_WORKS = {
    FREIRE_NS_MASSES: Reference(
        "Freire",
        "Masses of neutron stars (MPIfR)",
        "https://www3.mpifr-bonn.mpg.de/staff/pfreire/NS_masses.html",
    ),
    IOFFE_COOLING: Reference(
        "Potekhin et al. 2020",
        "Thermal luminosities of cooling neutron stars (MNRAS 496, 5052)",
        "https://doi.org/10.1093/mnras/staa1871",
    ),
    MCGILL_MAGNETARS: literature.REFERENCES["olausen_kaspi_2014"],
}
# The DR4 papers have no journal reference yet.
GAIA_DR4_PAPER = Reference(
    "Gaia Collaboration 2026b",
    "Gaia Data Release 4: Content and properties",
    "https://www.cosmos.esa.int/web/gaia/dr4-papers",
)
GAIA_DR3_ORBITS_PAPER = Reference(
    "Gaia Collaboration, Arenou et al. 2023",
    "Gaia Data Release 3. Stellar multiplicity, a teaser for the hidden treasure"
    " (A&A 674, A34)",
    "https://ui.adsabs.harvard.edu/abs/2023A&A...674A..34G",
)
ADS_URL = "https://ui.adsabs.harvard.edu/abs/"
# Year, journal, volume, qualifier, page and initial: 19 characters. A volume
# of five digits takes the journal's last place ("2020ATel13452....1K").
BIBCODE = re.compile(
    r"(?<!\S)(\d{4}[A-Za-z&.]{4}[\w&.][\w.]{4}[\w.][\w.]{4}[A-Z.])(?=[\s,]|$)"
)
# An MSC note of an orbit from Gaia DR3.
GAIA_NOTE = re.compile(r"^(NSS|DR3)\b")


def _bibcode_url(text: str) -> str | None:
    found = BIBCODE.search(text)
    return None if found is None else ADS_URL + quote(found[1], safe="")


def work(source: str, reference: str | None) -> dict[str, str | None] | None:
    """The `short`, `title` and `url` of the work that a reference key of
    `source` names, None when the constants do not give it."""
    if source == IOFFE_COOLING and (url := _bibcode_url(reference or "")):
        return {"short": None, "title": None, "url": url}
    if source in CATALOGUE_WORKS:
        return CATALOGUE_WORKS[source]._asdict()
    if not reference:
        return None
    if source in (LITERATURE, MAGELLANIC_CLOUDS.name) or source in X_RAY_BINARIES:
        paper = PAPERS.get(reference)
        if paper is not None:
            return paper._asdict()
    if source == BLACK_HOLE_LITERATURE:
        paper = black_holes.REFERENCES.get(reference)
        return None if paper is None else paper._asdict()
    if source == GAIA_ORBITS:
        return GAIA_DR4_PAPER._asdict()
    if source == MSC and GAIA_NOTE.match(reference):
        return GAIA_DR3_ORBITS_PAPER._asdict()
    bibcodes = (SBX, MSC, VAN_DEN_BOSCH_2016, AGN_BLACK_HOLE_MASSES, *X_RAY_BINARIES)
    if source in bibcodes and (url := _bibcode_url(reference)):
        return {"short": None, "title": None, "url": url}
    return None


def cite(item: dict) -> dict:
    """A CITATION from a `tables.REFERENCE` item."""
    found = work(item["source"], item["reference"]) or dict.fromkeys(CITED)
    return {"source": item["source"], "reference": item["reference"], **found}
