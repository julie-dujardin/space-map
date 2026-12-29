"""`space-map-export --only extrasolar`: the registry's tables as served files.

The export builds into `v1/.x-staging/` beside the served `v1/x/` and swaps it
into place only when every check passes. A failed run leaves the previous
export as it was. The checks:

- no ingest has merges that no one has reviewed;
- every row holds an ID that the registry has, with the status the row shows;
- every ID that the previous export serves is still served with all its
  catalogue ids, or is an alias or retired in the registry. The ids of a
  source that is not permanent, such as Wikidata, may change, and an ingest
  since the previous export may delete a link (`Registry.record_deletes`).
  The previous export stands for the live site until the serving is decided;
- the matched sky cultures come from the registry ingest that the export
  reads;
- the Interior table holds only live IDs, as the registry's tables do;
- the star systems hold together, with their Metadata links (`systems`);
- every Redshift, Population and Galaxy group row has a live Metadata row,
  and the table's bit of the Metadata mask is on the IDs with a row there and
  on no other;
- every planet host and system is live with its rows, and every planet that
  the previous export serves is still served, or its number is retired or an
  alias, or its host is no longer live.

The export holds a shared lock on the registry for the whole run, so no
ingest starts and no table version changes under it. Every job gets the
registry object that the export read under the lock, so all jobs read the
table versions that metadata.json names.

Scratch goes in `Layout.scratch`, on local disk for the served root. Before
the tiles: the Interior rows and the surface values (`surface`), one file for
each sky region. Then the render rows and the radii of the Metadata rows,
which the planets read for their hosts, and the render rows of the galaxy
tree in `gx/`. Then it is removed.

The files of the tables and render trees wait in `Layout.pending`, on local
disk too, until the token of their table or tree is known (`_publish`).
"""

import fcntl
import json
import logging
import multiprocessing
import re
import shutil
import time
from collections import Counter
from collections.abc import Callable, Generator
from concurrent.futures import (
    FIRST_COMPLETED,
    Future,
    ProcessPoolExecutor,
    ThreadPoolExecutor,
    wait,
)
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.constants.galaxies import families as galaxy_families
from space_map_data.constants.manifests.catalogues import load_catalogues
from space_map_data.constants.nebulae import families as nebula_families
from space_map_data.constants.stars.families import (
    FAMILIES,
    MASK_COLUMNS,
    PARENTS,
    STAR_FAMILY_PAGES,
    TREES,
)
from space_map_data.download.providers.catalogues import allwise
from space_map_data.download.providers.stars import (
    el_badry,
    msc,
    obrien_white_dwarfs,
    orb6,
    sbx,
    wds,
)
from space_map_data.download.providers.stars.iau_names import PAGE_URL as IAU_URL
from space_map_data.export import swap
from space_map_data.export.credit_kind import CATALOGUE, PAPER, classified
from space_map_data.export.extrasolar import (
    census,
    container,
    galaxy_tree,
    labels,
    nebulae,
    planets,
    render,
    shapes,
    skycultures,
    system_index,
    systems,
    tiles,
)
from space_map_data.export.extrasolar.container import Written
from space_map_data.export.extrasolar.tiles import (
    MAX_ROWS,
    Previous,
    Problems,
    Split,
    UnitJob,
)
from space_map_data.export.objects.stars import planet_host_pages
from space_map_data.export.swap import ExportRefused
from space_map_data.export.systems import TextureLayers
from space_map_data.export.wikidata import WikidataEntityCache
from space_map_data.extrasolar import surface
from space_map_data.extrasolar.galaxies import images
from space_map_data.extrasolar.interiors import schema as interior_schema
from space_map_data.extrasolar.interiors import table as interiors
from space_map_data.extrasolar.nebulae.shapes import build as shape_build
from space_map_data.extrasolar.registry import Registry, RegistryError
from space_map_data.extrasolar.sky import GAIA_EPOCH, REGION_COUNT, REGION_SHIFT
from space_map_data.extrasolar.sources import xray_binaries
from space_map_data.extrasolar.sources.galaxies import GalaxyMoved, home_galaxy
from space_map_data.extrasolar.tables import (
    ABELL,
    ACKER_1992,
    AGN_BLACK_HOLE_MASSES,
    ALLWISE,
    BARNARD,
    BASS_DR2,
    BAUMGARDT,
    BAUMGARDT_LOCAL_GROUP,
    BICA_2008,
    BICA_2008_NEBULAE,
    BICA_2020,
    BICA_2020_NEBULAE,
    BLACK_HOLE_LITERATURE,
    BLACK_HOLE_MASS,
    BOLOGNA,
    BOZZETTO_2017,
    BUTA_2015,
    CEDERBLAD,
    COSMICFLOWS_4,
    COSMICFLOWS_4_GROUPS,
    DE_BLOK_2008,
    DENG_2026,
    DESI_DR1,
    DESIVAST,
    DOBASHI,
    EINASTO_2001,
    ERASS1,
    EXTENDED,
    FERMI_4LAC,
    FREW_2016,
    GALAXY_BLACK_HOLES,
    GALAXY_GROUP,
    GALAXY_LITERATURE,
    GALAXY_LITERATURE_CLAIMS,
    GALAXY_ZOO_DESI,
    GREEN,
    HARRIS,
    HASH,
    HECATE,
    HERRERA_ENDOQUI_2015,
    HUNT_REFFERT_CLUSTERS,
    HUXOR,
    IYE_2019,
    KOURKCHI_TULLY_2017,
    KOURKCHI_TULLY_ASSOCIATIONS,
    LVDB,
    LVDB_CLUSTERS,
    LVG,
    LYNDS_BRIGHT,
    LYNDS_DARK,
    MAGAKIAN,
    MAGGI_2019,
    MCXC_II,
    METADATA,
    MOCADB,
    MSCC,
    MSCC_CLUSTERS,
    NAIR_ABRAHAM_2010,
    NED_LVS,
    OH_2015,
    OPENNGC_GALAXIES,
    OPENNGC_NEBULAE,
    POINT_SOURCE,
    POPULATION,
    PSZ2,
    PUSTILNIK_2019,
    QUINTANA,
    RANASINGHE_LEAHY_2022,
    RCW,
    REDSHIFT,
    REID_2019,
    REIPURTH,
    ROMA_BZCAT,
    SALO_2015,
    SDSS_DR17,
    SGA_2020,
    SHARPLESS,
    SHEN_2025,
    SSCC,
    TABLES,
    TEMPEL_2017,
    THREE_CRR,
    TULLY_2015,
    TYLENDA_2003,
    UCC,
    ULX,
    VAN_DEN_BERGH,
    VAN_DEN_BERGH_HERBST,
    VAN_DEN_BOSCH_2016,
    VINCENT_2024,
    WALTON_2022_ULX,
    WANG_2025,
    WHITE_DWARF_FIT,
    WHITE_DWARF_SPECTRA,
    WISE_HII,
    WRIGHT,
    XRB_PAPERS,
    ZUCKER_2019,
    ZUCKER_2020,
    TableDef,
)
from space_map_data.skycultures.licences import (
    NON_COMMERCIAL,
    OPEN,
    UNDECIDED,
    combined,
)
from space_map_data.utils.paths import (
    EXPORT_DIR,
    EXTRASOLAR_SCRATCH_DIR,
    REGISTRY_ROOT,
    TILES_DIR,
)

logger = logging.getLogger(__name__)

METADATA_FILE = "metadata.json"
# The brightest stars of each family, for the family pages of the main
# export. Clients do not read it, so it is not in METADATA_FILE.
FAMILIES_FILE = "families.json"
# The brightest galaxies of each galaxy family, for the main export, as
# FAMILIES_FILE.
GALAXY_FAMILIES_FILE = "galaxy-families.json"
# The galaxies' level-2 images, beside `x` under `v1` (`images.write_images`).
IMAGE_TREE = images.IMAGE_TREE
# The `v1` of the main export, whose texture bundles hold the planets' maps.
TEXTURES_ROOT = EXPORT_DIR / "v1"
# A worker holds the rows of a whole region, and the dense regions of the
# Galactic plane sit side by side: eight of them at once outgrow the machine.
# A Point source tile job, the heaviest, peaks at about 2.3 kB a row.
ROWS_IN_FLIGHT = 8_000_000


def families_file(root: Path, name: str = FAMILIES_FILE) -> Path:
    """The family lists `name` (FAMILIES_FILE or GALAXY_FAMILIES_FILE) of the
    served export at `root` (its `v1/x`)."""
    path = root / name
    if not path.exists():
        raise FileNotFoundError(
            f"{path} is missing: run `space-map-export --only extrasolar` before"
            " the full export"
        )
    return path


# The tier of each white-dwarf catalogue, by source name (its manifest key).
_REMNANT_TIERS = {c.key: c.distribution for c in load_catalogues("stellar-remnants")}
# Every file holds values of Gaia DR4 (CC BY-NC 3.0 IGO), of the star system
# catalogues, whose trees reach Metadata, Point source, System, the render
# tree and the planet files, of the X-ray binary catalogues, whose binaries
# reach Metadata, Point source and System, and of the catalogues of
# white-dwarf spectra, which give Metadata its `white dwarf` classes. A file
# takes the strictest of their tiers.
DISTRIBUTION = combined(
    NON_COMMERCIAL,
    wds.DISTRIBUTION,
    msc.DISTRIBUTION,
    el_badry.DISTRIBUTION,
    *xray_binaries.TIERS,
    *(_REMNANT_TIERS[name] for name in WHITE_DWARF_SPECTRA),
)
# The catalogue of each source of the galaxy, star-cluster and nebula tables:
# its key in the galaxy, galaxy-structure, black-hole, star-cluster or nebula
# manifest, or the AllWISE provider. Two passes of one catalogue share its
# key. The tier of a source is the `distribution` of its catalogue
# (GALAXY_CATALOGUE_TIERS). The galaxy list and the paper table of central
# black holes hold values of papers, so they are open, as is the pass that
# mints the holes.
GALAXY_SOURCE_CATALOGUES = {
    LVDB: "lvdb",
    LVG: "lvg",
    HECATE: "hecate",
    COSMICFLOWS_4: "cosmicflows-4",
    NED_LVS: "ned-lvs",
    DESI_DR1: "desi-dr1",
    SDSS_DR17: "sdss-dr17",
    ALLWISE: "allwise",
    SGA_2020: "sga-2020",
    SALO_2015: "salo-2015",
    DE_BLOK_2008: "de-blok-2008",
    OH_2015: "oh-2015",
    IYE_2019: "iye-2019",
    BUTA_2015: "buta-2015",
    HERRERA_ENDOQUI_2015: "herrera-endoqui-2015",
    NAIR_ABRAHAM_2010: "nair-abraham-2010",
    OPENNGC_GALAXIES: "openngc",
    GALAXY_ZOO_DESI: "galaxy-zoo-desi",
    PUSTILNIK_2019: "pustilnik-2019",
    DESIVAST: "desivast",
    BASS_DR2: "bass-dr2",
    THREE_CRR: "3crr",
    FERMI_4LAC: "fermi-4lac-dr3",
    ROMA_BZCAT: "roma-bzcat-5",
    COSMICFLOWS_4_GROUPS: "cosmicflows-4",
    KOURKCHI_TULLY_2017: "kourkchi-tully-2017",
    KOURKCHI_TULLY_ASSOCIATIONS: "kourkchi-tully-2017",
    TULLY_2015: "tully-2015",
    TEMPEL_2017: "tempel-2017",
    ABELL: "abell-aco",
    MSCC_CLUSTERS: "mscc",
    MCXC_II: "mcxc-ii",
    PSZ2: "planck-psz2",
    ERASS1: "erass1-clusters",
    MSCC: "mscc",
    SSCC: "mscc",
    EINASTO_2001: "einasto-2001",
    BAUMGARDT: "baumgardt-globular-clusters",
    BAUMGARDT_LOCAL_GROUP: "baumgardt-globular-clusters",
    LVDB_CLUSTERS: "lvdb",
    HARRIS: "harris-2010",
    HUNT_REFFERT_CLUSTERS: "hunt-reffert-2024",
    MOCADB: "mocadb",
    UCC: "ucc",
    QUINTANA: "quintana-2026",
    WRIGHT: "wright-2020",
    BICA_2020: "bica-2020",
    BICA_2008: "bica-2008",
    BOLOGNA: "bologna-rbc-v5",
    HUXOR: "huxor-2014",
    HASH: "hash",
    GREEN: "green-2024",
    WISE_HII: "wise-hii",
    WANG_2025: "wang-2025",
    VAN_DEN_BERGH: "van-den-bergh-1966",
    VAN_DEN_BERGH_HERBST: "van-den-bergh-herbst-1975",
    MAGAKIAN: "magakian-2003",
    REIPURTH: "reipurth-1999",
    SHARPLESS: "sharpless-1959",
    RCW: "rcw-1960",
    LYNDS_BRIGHT: "lynds-bright-1965",
    CEDERBLAD: "cederblad-1946",
    LYNDS_DARK: "lynds-dark-1962",
    BARNARD: "barnard-1927",
    DOBASHI: "dobashi-2005",
    BOZZETTO_2017: "bozzetto-2017",
    MAGGI_2019: "maggi-2019",
    BICA_2020_NEBULAE: "bica-2020",
    BICA_2008_NEBULAE: "bica-2008",
    OPENNGC_NEBULAE: "openngc",
    REID_2019: "reid-2019",
    SHEN_2025: "shen-2025",
    RANASINGHE_LEAHY_2022: "ranasinghe-leahy-2022",
    ZUCKER_2020: "zucker-2020",
    ZUCKER_2019: "zucker-2019",
    FREW_2016: "frew-2016",
    DENG_2026: "deng-2026",
    TYLENDA_2003: "tylenda-2003",
    ACKER_1992: "acker-1992",
    AGN_BLACK_HOLE_MASSES: "agn-black-hole-mass-database",
    VAN_DEN_BOSCH_2016: "van-den-bosch-2016",
    WALTON_2022_ULX: "walton-2022-ulx",
}
# The flow model gives the redshift distance of each table.
FLOW_CATALOGUE = "2mpp"
# The adopted distance of a row also takes candidates from the rows of these
# tables (`extrasolar/galaxies/tree.py`).
DISTANCE_INPUTS = {
    REDSHIFT.slug: (GALAXY_GROUP,),
    POPULATION.slug: (REDSHIFT, GALAXY_GROUP),
    GALAXY_GROUP.slug: (REDSHIFT,),
    EXTENDED.slug: (REDSHIFT, GALAXY_GROUP),
    BLACK_HOLE_MASS.slug: (REDSHIFT, GALAXY_GROUP),
    ULX.slug: (REDSHIFT, GALAXY_GROUP),
}
GAIA_CATALOGUE = "gaia-dr4"
# The catalogues that feed a table outside its groups: the links of Extended
# (`nebulae/distances.py`), the cloud sizes that check Dobashi's names
# (`nebulae/dobashi.py`), and the Gaia parallaxes of its linked stars, which
# give adopted distances.
OTHER_INPUTS = {
    EXTENDED.slug: (
        "gonzalez-santamaria-2021",
        "chornay-walton-2021",
        "snrcat",
        "dutra-bica-2002",
        GAIA_CATALOGUE,
    )
}


# A manifest `license` that opens with a licence, and the acknowledgement it
# asks for.
_LICENCE = re.compile(r"^(?:GPL-\d\.\d|CC0 1\.0|CC BY(?:-[A-Z]+)* \d\.\d)")
_ACKNOWLEDGEMENT = re.compile(r'acknowledgement: "([^"]+)"')

GALAXY_CATALOGUE_TIERS = {
    **{
        c.key: c.distribution
        for group in (
            "galaxies",
            "galaxy-structure",
            "black-holes",
            "star-clusters",
            "nebulae",
        )
        for c in load_catalogues(group)
    },
    "allwise": allwise.DISTRIBUTION,
    GAIA_CATALOGUE: NON_COMMERCIAL,
}


def _catalogue_tier(key: str) -> str:
    tier = GALAXY_CATALOGUE_TIERS[key]
    if tier == UNDECIDED:
        raise ValueError(f"galaxy catalogue {key} has no tier in its manifest")
    return tier


def source_tier(table: TableDef) -> str:
    """The strictest tier of the sources of a galaxy table and of its adopted
    distance. The best source wins whatever its tier, so there is no open
    fallback."""
    tables = (table, *DISTANCE_INPUTS[table.slug])
    papers = {
        GALAXY_LITERATURE,
        GALAXY_LITERATURE_CLAIMS,
        BLACK_HOLE_LITERATURE,
        GALAXY_BLACK_HOLES,
    }
    sources = {
        s
        for t in tables
        for group in t.groups
        for s in set(group.sources) - {d.place for d in group.demoted}
    }
    keys = {GALAXY_SOURCE_CATALOGUES[s] for s in sources - papers}
    keys |= {FLOW_CATALOGUE, *OTHER_INPUTS.get(table.slug, ())}
    tiers = [_catalogue_tier(key) for key in sorted(keys)]
    return combined(OPEN, *tiers)


# The Interior table holds the MIST tracks.
INTERIOR_DISTRIBUTION = combined(DISTRIBUTION, interior_schema.DISTRIBUTION)
# The White-dwarf fit table also holds Vincent et al. 2024's classes.
WHITE_DWARF_FIT_DISTRIBUTION = combined(DISTRIBUTION, _REMNANT_TIERS[VINCENT_2024])
GALAXY_TABLES = {
    table.slug: table
    for table in (REDSHIFT, POPULATION, GALAXY_GROUP, EXTENDED, BLACK_HOLE_MASS, ULX)
}


def table_distribution(slug: str) -> str:
    """The tier of a table. The galaxy tables hold no Gaia value. Their tiers
    are read at the export, so an undecided source stops the export and not
    an import of this module."""
    if slug == interior_schema.SLUG:
        return INTERIOR_DISTRIBUTION
    if slug == WHITE_DWARF_FIT.slug:
        return WHITE_DWARF_FIT_DISTRIBUTION
    if slug in GALAXY_TABLES:
        return source_tier(GALAXY_TABLES[slug])
    return DISTRIBUTION


# A rebuilt shape's own kind is `rebuilt-from-paper`.
MEASURED_SHAPE = "measured"


def shape_distribution(shape_files: shapes.Result) -> str:
    """The shape files take Extended's tier, as their scale is its adopted
    distance, and that of each measured shape's catalogue. A shape rebuilt
    from the numbers a paper prints is open, as the galaxy list is."""
    measured = [
        _catalogue_tier(source)
        for source, kind in shape_files.sources.items()
        if kind == MEASURED_SHAPE
    ]
    return combined(table_distribution(EXTENDED.slug), *measured)


OPENNGC_KEY = GALAXY_SOURCE_CATALOGUES[OPENNGC_NEBULAE]


def nebula_credits() -> list[dict]:
    """The credits of the catalogues that Extended reads. OpenNGC has one
    credit, which also serves its galaxy pass: the census counts that pass
    as OpenNGC. A nebula catalogue takes its credit from its manifest entry,
    with its authors and year as organisation, as for a paper. A CDS
    catalogue links its VizieR page, as CDS's terms page is the same for all
    of them. `key` is the value of the catalogue in the `*_source` columns. A
    catalogue of Extended's groups names its `sources`. A catalogue that only
    links a nebula to its distance serves the nebulae (`OTHER_INPUTS`)."""
    sources = {s for group in EXTENDED.groups for s in group.sources}
    keys = {GALAXY_SOURCE_CATALOGUES[s] for s in sources}
    keys |= set(OTHER_INPUTS[EXTENDED.slug]) - {GAIA_CATALOGUE}

    def credited(key: str) -> dict:
        own = tuple(sorted(s for s in sources if GALAXY_SOURCE_CATALOGUES[s] == key))
        return {"sources": own} if own else {"objects": [census.NEBULA]}

    out = []
    if OPENNGC_KEY in keys:
        out.append({**skycultures.OPENNGC, "key": OPENNGC_KEY, **credited(OPENNGC_KEY)})
    for c in load_catalogues("nebulae"):
        if c.key not in keys:
            continue
        entry = {
            **credited(c.key),
            "key": c.key,
            "name": c.title,
            "kind": CATALOGUE,
            "organisation": shapes.authors_year(c.reference),
            "source": c.terms_url
            if c.cds is None
            else f"https://cdsarc.cds.unistra.fr/viz-bin/cat/{c.cds.catalogue}",
            "citation": c.reference,
        }
        if licence := _LICENCE.match(c.license):
            entry["license"] = licence[0]
        if thanks := _ACKNOWLEDGEMENT.search(" ".join(c.license.split())):
            entry["attribution"] = thanks[1]
        out.append(entry)
    return out


def galaxy_tree_distribution() -> str:
    """The galaxy tree places the rows of Redshift and Population."""
    return combined(
        table_distribution(REDSHIFT.slug), table_distribution(POPULATION.slug)
    )


FRAME = (
    f"ICRS equatorial axes, origin at the solar system barycentre, epoch J{GAIA_EPOCH}"
)
LITERATURE_URL = (
    "https://github.com/julie-dujardin/space-map/blob/main/data/src/space_map_data"
    "/constants/stars/literature.py"
)
# The text that DESI's acknowledgments page asks for, in full.
_DESI_ACKNOWLEDGEMENT = (
    "This research used data obtained with the Dark Energy Spectroscopic"
    " Instrument (DESI). DESI construction and operations is managed by"
    " the Lawrence Berkeley National Laboratory. This material is based"
    " upon work supported by the U.S. Department of Energy, Office of"
    " Science, Office of High-Energy Physics, under Contract No."
    " DE–AC02–05CH11231, and by the National Energy Research Scientific"
    " Computing Center, a DOE Office of Science User Facility under the"
    " same contract. Additional support for DESI was provided by the U.S."
    " National Science Foundation (NSF), Division of Astronomical Sciences"
    " under Contract No. AST-0950945 to the NSF’s National Optical-Infrared"
    " Astronomy Research Laboratory; the Science and Technology Facilities"
    " Council of the United Kingdom; the Gordon and Betty Moore Foundation;"
    " the Heising-Simons Foundation; the French Alternative Energies and"
    " Atomic Energy Commission (CEA); the National Council of Humanities,"
    " Science and Technology of Mexico (CONAHCYT); the Ministry of Science"
    " and Innovation of Spain (MICINN), and by the DESI Member"
    " Institutions: www.desi.lbl.gov/collaborating-institutions. The DESI"
    " collaboration is honored to be permitted to conduct scientific"
    " research on I’oligam Du’ag (Kitt Peak), a mountain with particular"
    " significance to the Tohono O’odham Nation. Any opinions, findings,"
    " and conclusions or recommendations expressed in this material are"
    " those of the author(s) and do not necessarily reflect the views of"
    " the U.S. National Science Foundation, the U.S. Department of Energy,"
    " or any of the listed funding agencies."
)

# Each credit states its `kind` (`credit_kind`). A catalogue names its
# `sources` as the census does, and a work that the census does not count the
# `objects` it serves (`_served`).
CREDITS = (
    {
        "name": "Gaia Data Release 4",
        "organisation": "ESA/Gaia/DPAC",
        "source": "https://www.cosmos.esa.int/web/gaia/dr4",
        "license": "CC BY-NC 3.0 IGO",
        "attribution": (
            "This work has made use of data from the European Space Agency (ESA)"
            " mission Gaia (https://www.cosmos.esa.int/gaia), processed by the"
            " Gaia Data Processing and Analysis Consortium (DPAC,"
            " https://www.cosmos.esa.int/web/gaia/dpac/consortium). Funding for"
            " the DPAC has been provided by national institutions, in particular"
            " the institutions participating in the Gaia Multilateral Agreement."
        ),
        "citation": (
            "Gaia Collaboration 2026b, Gaia Data Release 4: Content and properties"
        ),
        "kind": CATALOGUE,
        "sources": ("gaia-dr4", "gaia-dr4-nss"),
    },
    {
        "name": "The PASTEL catalogue, 2020 version (B/pastel)",
        "organisation": "Soubiran et al. 2016",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/B/pastel",
        "citation": "Soubiran et al. 2016, A&A 591, A118",
        "kind": CATALOGUE,
        "sources": ("pastel-2020",),
    },
    {
        "name": "JMDC: JMMC Measured Stellar Diameters Catalogue (II/345)",
        "organisation": "Duvert 2016",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/II/345",
        "citation": "Duvert 2016, VizieR On-line Data Catalog II/345",
        "kind": CATALOGUE,
        "sources": ("jmdc",),
    },
    # SIMBAD places the PASTEL designations and the GCVS names, links the ATNF
    # pulsars, joins the planet catalogues and gives the named stars.
    {**skycultures.SIMBAD, "sources": ("simbad",)},
    {
        "name": "APOGEE DR17",
        "organisation": "SDSS-IV",
        "source": "https://www.sdss4.org/dr17/irspec/",
        "attribution": (
            "Funding for the Sloan Digital Sky Survey IV has been provided by the"
            " Alfred P. Sloan Foundation, the U.S. Department of Energy Office of"
            " Science, and the Participating Institutions."
        ),
        "citation": "Abdurro'uf et al. 2022, ApJS 259, 35",
        "kind": CATALOGUE,
        "sources": ("apogee-dr17",),
    },
    {
        "name": "M dwarfs of LAMOST DR10 via Cycle-StarNet",
        "organisation": "Zhang et al. 2025",
        "source": "https://doi.org/10.5281/zenodo.14030249",
        "license": "CC BY 4.0",
        "citation": "Zhang, Zhang, Ting et al. 2025, ApJS 277, 47",
        "kind": CATALOGUE,
        "sources": ("lamost-dr10",),
    },
    # The Gaia DR3 id of each LAMOST spectrum.
    {
        "name": "LAMOST DR10 v2.0 LRS catalogue of M stars",
        "organisation": "National Astronomical Observatories, Chinese Academy of Sciences",
        "source": "https://www.lamost.org/dr10/v2.0/",
        "attribution": (
            "Guoshoujing Telescope (the Large Sky Area Multi-Object Fiber"
            " Spectroscopic Telescope LAMOST) is a National Major Scientific Project"
            " built by the Chinese Academy of Sciences. Funding for the project has"
            " been provided by the National Development and Reform Commission."
            " LAMOST is operated and managed by the National Astronomical"
            " Observatories, Chinese Academy of Sciences."
        ),
        "kind": CATALOGUE,
        "sources": ("lamost-dr10",),
    },
    {
        "name": "General Catalogue of Variable Stars, GCVS 5.1",
        "organisation": "Samus et al. 2017",
        "source": "http://www.sai.msu.su/gcvs/gcvs/",
        # The full reference that the GCVS terms ask for.
        "citation": (
            "Samus N.N., Kazarovets E.V., Durlevich O.V., Kireeva N.N.,"
            " Pastukhova E.N., General Catalogue of Variable Stars: Version GCVS"
            " 5.1, Astronomy Reports, 2017, vol. 61, No. 1, p. 80-88"
        ),
        "kind": CATALOGUE,
        "sources": ("gcvs-5.1",),
    },
    {
        "name": "SPICY, the Spitzer/IRAC candidate YSO catalogue",
        "organisation": "Kuhn et al. 2021",
        "source": "https://doi.org/10.26131/IRSA556",
        "citation": "Kuhn et al. 2021, ApJS 254, 33",
        "kind": CATALOGUE,
        "sources": ("spicy",),
    },
    # The age catalogues.
    {
        "name": "APOKASC-3 (J/ApJS/276/69)",
        "organisation": "Pinsonneault et al. 2025",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJS/276/69",
        "citation": "Pinsonneault et al. 2025, ApJS 276, 69",
        "kind": CATALOGUE,
        "sources": ("apokasc-3",),
    },
    {
        "name": "Ages of subgiant stars (J/other/Nat/603.599)",
        "organisation": "Xiang & Rix 2022",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/other/Nat/603.599",
        "citation": "Xiang & Rix 2022, Nature 603, 599",
        "kind": CATALOGUE,
        "sources": ("xiang-rix-2022",),
    },
    {
        "name": "The ages of early-type stars (J/ApJ/804/146)",
        "organisation": "David & Hillenbrand 2015",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJ/804/146",
        "citation": "David & Hillenbrand 2015, ApJ 804, 146",
        "kind": CATALOGUE,
        "sources": ("david-hillenbrand-2015",),
    },
    {
        "name": "Activity ages of the nearest solar-type dwarfs (J/ApJ/687/1264)",
        "organisation": "Mamajek & Hillenbrand 2008",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJ/687/1264",
        "citation": "Mamajek & Hillenbrand 2008, ApJ 687, 1264",
        "kind": CATALOGUE,
        "sources": ("mamajek-hillenbrand-2008",),
    },
    {
        "name": "Bayesian stellar parameters of the Lick giants (J/A+A/616/A33)",
        "organisation": "Stock, Reffert & Quirrenbach 2018",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/616/A33",
        "citation": "Stock, Reffert & Quirrenbach 2018, A&A 616, A33",
        "kind": CATALOGUE,
        "sources": ("stock-2018",),
    },
    {
        "name": "Geneva-Copenhagen Survey re-analysis (J/A+A/530/A138)",
        "organisation": "Casagrande et al. 2011",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/530/A138",
        "citation": "Casagrande et al. 2011, A&A 530, A138",
        "kind": CATALOGUE,
        "sources": ("casagrande-2011",),
    },
    # The reference and the URL that the ATNF terms ask for.
    {
        "name": "ATNF Pulsar Catalogue",
        "organisation": "Manchester et al. 2005",
        "source": "https://www.atnf.csiro.au/research/pulsar/psrcat",
        "license": "GPL v3 or later",
        "citation": (
            "Manchester R. N., Hobbs G. B., Teoh A. & Hobbs M., The ATNF Pulsar"
            " Catalogue, Astronomical Journal, 129, 1993-2006 (2005)"
        ),
        "kind": CATALOGUE,
        "sources": ("atnf-psrcat",),
    },
    # The reference and the URL that the McGill page asks for.
    {
        "name": "McGill Online Magnetar Catalog",
        "organisation": "Olausen & Kaspi 2014",
        "source": "http://www.physics.mcgill.ca/~pulsar/magnetar/main.html",
        "citation": "Olausen & Kaspi 2014, ApJS 212, 6",
        "kind": CATALOGUE,
        "sources": ("mcgill-magnetars",),
    },
    {
        "name": "FAST Galactic Plane Pulsar Snapshot survey: new pulsars",
        "organisation": "Han et al. 2021",
        "source": "http://zmtt.bao.ac.cn/GPPS/GPPSnewPSR.html",
        "citation": "Han et al. 2021, RAA 21, 107",
        "kind": CATALOGUE,
        "sources": ("fast-gpps",),
    },
    {
        "name": "Pulsar parallaxes",
        "organisation": "S. Chatterjee, Cornell University",
        "source": "https://hosting.astro.cornell.edu/research/parallax/",
        "kind": CATALOGUE,
        "sources": ("atnf-psrcat",),
    },
    {
        "name": "Pulsars in globular clusters",
        "organisation": "P. C. C. Freire, MPIfR",
        "source": "https://www3.mpifr-bonn.mpg.de/staff/pfreire/GCpsr.html",
        "kind": CATALOGUE,
        "sources": ("atnf-psrcat",),
    },
    # Freire asks for the papers of the masses, else Özel & Freire 2016. Its
    # masses and Ioffe's temperatures ride on the pulsars' rows, so they credit
    # the stars.
    {
        "name": "Masses of neutron stars",
        "organisation": "P. C. C. Freire, MPIfR",
        "source": "https://www3.mpifr-bonn.mpg.de/staff/pfreire/NS_masses.html",
        "citation": "Özel & Freire 2016, ARA&A 54, 401",
        "kind": CATALOGUE,
        "objects": [census.STAR],
    },
    {
        "name": "Thermal luminosities of cooling neutron stars",
        "organisation": "Potekhin et al. 2020, Ioffe Institute",
        "source": "https://www.ioffe.ru/astro/NSG/thermal/cooldat.html",
        "citation": "Potekhin et al. 2020, MNRAS 496, 5052",
        "kind": CATALOGUE,
        "objects": [census.STAR],
    },
    {
        "name": "The Third Fermi LAT Catalog of Gamma-ray Pulsars (3PC)",
        "organisation": "Smith et al. 2023",
        "source": "https://fermi.gsfc.nasa.gov/ssc/data/access/lat/3rd_PSR_catalog/",
        "license": "CC BY 4.0",
        "citation": "Smith et al. 2023, ApJ 958, 191",
        "kind": CATALOGUE,
        "sources": ("atnf-psrcat",),
    },
    # The DM distances of the GPPS pulsars, through PyGEDM.
    {
        "name": "YMW16 Galactic free-electron model",
        "organisation": "Yao, Manchester & Wang 2017",
        "source": "https://github.com/telegraphic/pygedm",
        "license": "GPL v3 or later",
        "citation": "Yao, Manchester & Wang 2017, ApJ 835, 29",
        "kind": PAPER,
        "sources": ("fast-gpps",),
    },
    {
        "name": "Hipparcos, the new reduction (I/311)",
        "organisation": "ESA",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/I/311",
        "citation": "van Leeuwen 2007, A&A 474, 653",
        "kind": CATALOGUE,
        "sources": ("hipparcos-2007",),
    },
    {
        "name": "The Hipparcos and Tycho Catalogues (I/239)",
        "organisation": "ESA",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/I/239",
        "citation": "ESA 1997, ESA SP-1200",
        "kind": CATALOGUE,
        "sources": ("hipparcos-1997",),
    },
    {
        "name": "Extended Hipparcos Compilation, XHIP (V/137D)",
        "organisation": "Anderson & Francis 2012",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/V/137D",
        "citation": "Anderson & Francis 2012, Astronomy Letters 38, 331",
        "kind": CATALOGUE,
        "sources": ("xhip",),
    },
    {
        "name": "The 10 parsec sample in the Gaia era (J/A+A/650/A201)",
        "organisation": "Reylé et al. 2021",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/650/A201",
        "license": "CC BY 4.0",
        "citation": "Reylé et al. 2021, A&A 650, A201",
        "kind": CATALOGUE,
        "sources": ("reyle-2021",),
    },
    {
        "name": "The UltracoolSheet 2.1.0",
        "organisation": "Best et al. 2025",
        "source": "https://doi.org/10.5281/zenodo.4169085",
        "license": "CC BY 4.0",
        "citation": "Best et al. 2025, The UltracoolSheet, Zenodo",
        "kind": CATALOGUE,
        "sources": ("ultracoolsheet",),
    },
    {**skycultures.HUNT_REFFERT, "sources": ("hunt-reffert-2024",)},
    {
        "name": "Distance to the Large Magellanic Cloud",
        "organisation": "Pietrzyński et al. 2019",
        "source": "https://doi.org/10.1038/s41586-019-0999-4",
        "citation": "Pietrzyński et al. 2019, Nature 567, 200",
        "kind": PAPER,
        "sources": ("magellanic-clouds",),
    },
    {
        "name": "Distance to the Small Magellanic Cloud",
        "organisation": "Graczyk et al. 2020",
        "source": "https://doi.org/10.3847/1538-4357/abbb2b",
        "citation": "Graczyk et al. 2020, ApJ 904, 13",
        "kind": PAPER,
        "sources": ("magellanic-clouds",),
    },
    # The depth surfaces of the Clouds (`galaxy/surfaces.py`).
    {
        "name": "OGLE-ing the Magellanic System: 3-D structure from classical Cepheids",
        "organisation": "Jacyszyn-Dobrzeniecka et al. 2016",
        "source": "https://ui.adsabs.harvard.edu/abs/2016AcA....66..149J",
        "citation": "Jacyszyn-Dobrzeniecka et al. 2016, Acta Astron. 66, 149",
        "kind": PAPER,
        "sources": ("magellanic-clouds",),
    },
    {
        "name": "OGLE-ing the Magellanic System: 3-D structure from RR Lyrae stars",
        "organisation": "Jacyszyn-Dobrzeniecka et al. 2017",
        "source": "https://ui.adsabs.harvard.edu/abs/2017AcA....67....1J",
        "citation": "Jacyszyn-Dobrzeniecka et al. 2017, Acta Astron. 67, 1",
        "kind": PAPER,
        "sources": ("magellanic-clouds",),
    },
    {
        "name": "SMASHing the LMC: a tidally induced warp in the outer LMC",
        "organisation": "Choi et al. 2018",
        "source": "https://doi.org/10.3847/1538-4357/aae083",
        "citation": "Choi et al. 2018, ApJ 866, 90",
        "kind": PAPER,
        "sources": ("magellanic-clouds",),
    },
    {
        "name": "A new method to measure and map the gas scale height of disk galaxies",
        "organisation": "Padoan et al. 2001",
        "source": "https://doi.org/10.1086/321735",
        "citation": "Padoan et al. 2001, ApJ 555, L33",
        "kind": PAPER,
        "sources": ("magellanic-clouds",),
    },
    {
        "name": "Shape of the outer stellar warp in the Large Magellanic Cloud disk",
        "organisation": "Saroon & Subramanian 2022",
        "source": "https://doi.org/10.1051/0004-6361/202141435",
        "citation": "Saroon & Subramanian 2022, A&A 666, A103",
        "kind": PAPER,
        "sources": ("magellanic-clouds",),
    },
    # The star systems: their pairs, hierarchy and component letters.
    {
        "name": "The Washington Double Star Catalog",
        "organisation": "U.S. Naval Observatory",
        "source": wds.HOME_URL,
        "attribution": wds.ACKNOWLEDGEMENT,
        "citation": "Mason et al. 2001, AJ 122, 3466",
        "kind": CATALOGUE,
        "sources": ("star-systems",),
    },
    {
        "name": "The Multiple Star Catalogue (MSC)",
        "organisation": "Tokovinin 2018",
        "source": msc.PAGE_URL,
        "citation": "Tokovinin 2018, ApJS 235, 6",
        "kind": CATALOGUE,
        "sources": ("star-systems",),
    },
    {
        "name": "Wide binaries from Gaia EDR3",
        "organisation": "El-Badry, Rix & Heintz 2021",
        "source": el_badry.DOI_URL,
        "license": "CC BY 4.0",
        "citation": "El-Badry, Rix & Heintz 2021, MNRAS 506, 2269",
        "kind": CATALOGUE,
        "sources": ("star-systems",),
    },
    # The X-ray binaries, and what the black-hole catalogues add to them.
    {
        "name": "A catalogue of low-mass X-ray binaries in the Galaxy",
        "organisation": "Fortin et al. 2024",
        "source": "https://binary-revolution.github.io/LMXBwebcat/",
        "license": "CC BY-SA 4.0",
        "citation": "Fortin et al. 2024, A&A 684, A124",
        "kind": CATALOGUE,
        "sources": ("fortin-lmxb",),
    },
    {
        "name": "A catalogue of high-mass X-ray binaries in the Galaxy",
        "organisation": "Fortin et al. 2023",
        "source": "https://binary-revolution.github.io/HMXBwebcat/",
        "license": "CC BY-SA 4.0",
        "citation": "Fortin et al. 2023, A&A 671, A149",
        "kind": CATALOGUE,
        "sources": ("fortin-hmxb",),
    },
    {
        "name": "WATCHDOG: Galactic black hole X-ray binaries",
        "organisation": "Tetarenko et al. 2016",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJS/222/15",
        "citation": "Tetarenko et al. 2016, ApJS 222, 15",
        "kind": CATALOGUE,
        "sources": ("watchdog",),
    },
    {
        "name": "BlackCAT: stellar-mass black holes in X-ray transients",
        "organisation": "Corral-Santana et al. 2016",
        "source": "https://www.astro.puc.cl/BlackCAT/",
        "citation": "Corral-Santana et al. 2016, A&A 587, A61",
        "kind": CATALOGUE,
        "sources": ("blackcat",),
    },
    # The orbits of the pairs.
    {
        "name": "Sixth Catalog of Orbits of Visual Binary Stars (ORB6)",
        "organisation": "U.S. Naval Observatory",
        "source": orb6.HOME_URL,
        "attribution": wds.ACKNOWLEDGEMENT,
        "citation": (
            "Matson, Williams, Hartkopf & Mason, Sixth Catalog of Orbits of"
            " Visual Binary Stars"
        ),
        "kind": CATALOGUE,
        "sources": ("star-systems",),
    },
    {
        "name": "The eXtended Catalogue of Spectroscopic Binary Orbits (SBX)",
        "organisation": "Université libre de Bruxelles",
        "source": sbx.HOME_URL,
        "license": "CC BY 4.0",
        "citation": "Merle et al. 2026, MNRAS 547, 2",
        "kind": CATALOGUE,
        "sources": ("star-systems",),
    },
    {
        "name": "Local Volume Database v1.1.1",
        "organisation": "Pace 2025",
        "source": "https://github.com/apace7/local_volume_database",
        "license": "CC0 1.0",
        "citation": "Pace 2025, OJAp 8, 142",
        "kind": CATALOGUE,
        "sources": ("lvdb",),
    },
    {
        "name": "Catalog and Atlas of the Local Volume Galaxies (LVG)",
        "organisation": "Karachentsev, Makarov & Kaisina 2013",
        "source": "https://www.sao.ru/lv/lvgdb/",
        "citation": "Karachentsev, Makarov & Kaisina 2013, AJ 145, 101",
        "kind": CATALOGUE,
        "sources": ("lvg",),
    },
    {**skycultures.HECATE, "sources": ("hecate",)},
    {
        "name": "Cosmicflows-4",
        "organisation": "Tully et al. 2023",
        "source": "https://edd.ifa.hawaii.edu/",
        "citation": "Tully et al. 2023, ApJ 944, 94",
        "kind": CATALOGUE,
        "sources": ("cosmicflows-4",),
    },
    {
        "name": "NED Local Volume Sample (NED-LVS)",
        "organisation": "NASA/IPAC Extragalactic Database, Cook et al. 2023",
        "source": "https://ned.ipac.caltech.edu/NED::LVS/",
        "citation": "Cook et al. 2023, ApJS 268, 14; doi:10.26132/NED8",
        "kind": CATALOGUE,
        "sources": ("ned-lvs",),
    },
    {
        "name": "DESI Data Release 1 redshift catalogue",
        "organisation": "DESI Collaboration",
        "source": "https://data.desi.lbl.gov/doc/releases/dr1/",
        "license": "CC BY 4.0",
        "attribution": _DESI_ACKNOWLEDGEMENT,
        "citation": (
            "DESI Collaboration 2026, AJ 171, 285; doi:10.3847/1538-3881/ae4c43"
        ),
        "kind": CATALOGUE,
        "sources": ("desi-dr1",),
    },
    {
        "name": "Siena Galaxy Atlas 2020 (SGA-2020)",
        "organisation": "Moustakas et al.",
        "source": "https://www.legacysurvey.org/sga/sga2020/",
        # The SGA acknowledgment and the Legacy Surveys one that it asks for.
        "attribution": (
            "The Siena Galaxy Atlas was made possible by funding support from the"
            " U.S. Department of Energy, Office of Science, Office of High Energy"
            " Physics under Award Number DE-SC0020086 and from the National Science"
            " Foundation under grant AST-1616414. The Legacy Surveys consist of three"
            " individual and complementary projects: the Dark Energy Camera Legacy"
            " Survey (DECaLS; Proposal ID #2014B-0404; PIs: David Schlegel and Arjun"
            " Dey), the Beijing-Arizona Sky Survey (BASS; NOAO Prop. ID #2015A-0801;"
            " PIs: Zhou Xu and Xiaohui Fan), and the Mayall z-band Legacy Survey"
            " (MzLS; Prop. ID #2016A-0453; PI: Arjun Dey). DECaLS, BASS and MzLS"
            " together include data obtained, respectively, at the Blanco telescope,"
            " Cerro Tololo Inter-American Observatory, NSF’s NOIRLab; the Bok"
            " telescope, Steward Observatory, University of Arizona; and the Mayall"
            " telescope, Kitt Peak National Observatory, NOIRLab. Pipeline"
            " processing and analyses of the data were supported by NOIRLab and the"
            " Lawrence Berkeley National Laboratory (LBNL). The Legacy Surveys"
            " project is honored to be permitted to conduct astronomical research on"
            " I’oligam Du’ag (Kitt Peak), a mountain with particular significance to"
            " the Tohono O’odham Nation. NOIRLab is operated by the Association of"
            " Universities for Research in Astronomy (AURA) under a cooperative"
            " agreement with the National Science Foundation. LBNL is managed by the"
            " Regents of the University of California under contract to the U.S."
            " Department of Energy. This project used data obtained with the Dark"
            " Energy Camera (DECam), which was constructed by the Dark Energy Survey"
            " (DES) collaboration. Funding for the DES Projects has been provided by"
            " the U.S. Department of Energy, the U.S. National Science Foundation,"
            " the Ministry of Science and Education of Spain, the Science and"
            " Technology Facilities Council of the United Kingdom, the Higher"
            " Education Funding Council for England, the National Center for"
            " Supercomputing Applications at the University of Illinois at"
            " Urbana-Champaign, the Kavli Institute of Cosmological Physics at the"
            " University of Chicago, Center for Cosmology and Astro-Particle Physics"
            " at the Ohio State University, the Mitchell Institute for Fundamental"
            " Physics and Astronomy at Texas A&M University, Financiadora de Estudos"
            " e Projetos, Fundacao Carlos Chagas Filho de Amparo, Financiadora de"
            " Estudos e Projetos, Fundacao Carlos Chagas Filho de Amparo a Pesquisa"
            " do Estado do Rio de Janeiro, Conselho Nacional de Desenvolvimento"
            " Cientifico e Tecnologico and the Ministerio da Ciencia, Tecnologia e"
            " Inovacao, the Deutsche Forschungsgemeinschaft and the Collaborating"
            " Institutions in the Dark Energy Survey. The Collaborating Institutions"
            " are Argonne National Laboratory, the University of California at Santa"
            " Cruz, the University of Cambridge, Centro de Investigaciones"
            " Energeticas, Medioambientales y Tecnologicas-Madrid, the University of"
            " Chicago, University College London, the DES-Brazil Consortium, the"
            " University of Edinburgh, the Eidgenossische Technische Hochschule (ETH)"
            " Zurich, Fermi National Accelerator Laboratory, the University of"
            " Illinois at Urbana-Champaign, the Institut de Ciencies de l’Espai"
            " (IEEC/CSIC), the Institut de Fisica d’Altes Energies, Lawrence Berkeley"
            " National Laboratory, the Ludwig Maximilians Universitat Munchen and the"
            " associated Excellence Cluster Universe, the University of Michigan,"
            " NSF’s NOIRLab, the University of Nottingham, the Ohio State University,"
            " the University of Pennsylvania, the University of Portsmouth, SLAC"
            " National Accelerator Laboratory, Stanford University, the University"
            " of Sussex, and Texas A&M University. BASS is a key project of the"
            " Telescope Access Program (TAP), which has been funded by the National"
            " Astronomical Observatories of China, the Chinese Academy of Sciences"
            " (the Strategic Priority Research Program “The Emergence of"
            " Cosmological Structures” Grant # XDB09000000), and the Special Fund for"
            " Astronomy from the Ministry of Finance. The BASS is also supported by"
            " the External Cooperation Program of Chinese Academy of Sciences (Grant"
            " # 114A11KYSB20160057), and Chinese National Natural Science Foundation"
            " (Grant # 12120101003, # 11433005). The Legacy Survey team makes use of"
            " data products from the Near-Earth Object Wide-field Infrared Survey"
            " Explorer (NEOWISE), which is a project of the Jet Propulsion"
            " Laboratory/California Institute of Technology. NEOWISE is funded by the"
            " National Aeronautics and Space Administration. The Legacy Surveys"
            " imaging of the DESI footprint is supported by the Director, Office of"
            " Science, Office of High Energy Physics of the U.S. Department of"
            " Energy under Contract No. DE-AC02-05CH11231, by the National Energy"
            " Research Scientific Computing Center, a DOE Office of Science User"
            " Facility under the same contract; and by the U.S. National Science"
            " Foundation, Division of Astronomical Sciences under Contract No."
            " AST-0950945 to NOAO."
        ),
        "citation": (
            "Moustakas et al. 2023, ApJS 269, 3; doi:10.3847/1538-4365/acfaa2"
        ),
        "kind": CATALOGUE,
        "sources": ("sga-2020",),
    },
    {
        "name": "SDSS DR17 spectroscopic catalogue",
        "organisation": "SDSS",
        "source": "https://www.sdss4.org/dr17/spectro/",
        "license": "Public domain",
        # DR17 holds the spectra of SDSS-I to IV: each phase's acknowledgement.
        "attribution": (
            "Funding for the SDSS and SDSS-II has been provided by the Alfred P."
            " Sloan Foundation, the Participating Institutions, the National Science"
            " Foundation, the U.S. Department of Energy, the National Aeronautics"
            " and Space Administration, the Japanese Monbukagakusho, the Max Planck"
            " Society, and the Higher Education Funding Council for England. The"
            " SDSS Web Site is http://www.sdss.org/. The SDSS is managed by the"
            " Astrophysical Research Consortium for the Participating Institutions."
            " The Participating Institutions are the American Museum of Natural"
            " History, Astrophysical Institute Potsdam, University of Basel,"
            " University of Cambridge, Case Western Reserve University, University"
            " of Chicago, Drexel University, Fermilab, the Institute for Advanced"
            " Study, the Japan Participation Group, Johns Hopkins University, the"
            " Joint Institute for Nuclear Astrophysics, the Kavli Institute for"
            " Particle Astrophysics and Cosmology, the Korean Scientist Group, the"
            " Chinese Academy of Sciences (LAMOST), Los Alamos National Laboratory,"
            " the Max-Planck-Institute for Astronomy (MPIA), the"
            " Max-Planck-Institute for Astrophysics (MPA), New Mexico State"
            " University, Ohio State University, University of Pittsburgh,"
            " University of Portsmouth, Princeton University, the United States"
            " Naval Observatory, and the University of Washington."
            " Funding for SDSS-III has been provided by the Alfred P. Sloan"
            " Foundation, the Participating Institutions, the National Science"
            " Foundation, and the U.S. Department of Energy Office of Science. The"
            " SDSS-III web site is http://www.sdss3.org/. SDSS-III is managed by"
            " the Astrophysical Research Consortium for the Participating"
            " Institutions of the SDSS-III Collaboration including the University"
            " of Arizona, the Brazilian Participation Group, Brookhaven National"
            " Laboratory, Carnegie Mellon University, University of Florida, the"
            " French Participation Group, the German Participation Group, Harvard"
            " University, the Instituto de Astrofisica de Canarias, the Michigan"
            " State/Notre Dame/JINA Participation Group, Johns Hopkins University,"
            " Lawrence Berkeley National Laboratory, Max Planck Institute for"
            " Astrophysics, Max Planck Institute for Extraterrestrial Physics, New"
            " Mexico State University, New York University, Ohio State University,"
            " Pennsylvania State University, University of Portsmouth, Princeton"
            " University, the Spanish Participation Group, University of Tokyo,"
            " University of Utah, Vanderbilt University, University of Virginia,"
            " University of Washington, and Yale University."
            " Funding for the Sloan Digital Sky Survey IV has been provided by the"
            " Alfred P. Sloan Foundation, the U.S. Department of Energy Office of"
            " Science, and the Participating Institutions. SDSS acknowledges"
            " support and resources from the Center for High-Performance Computing"
            " at the University of Utah. The SDSS web site is www.sdss4.org."
            " SDSS is managed by the Astrophysical Research Consortium for the"
            " Participating Institutions of the SDSS Collaboration including the"
            " Brazilian Participation Group, the Carnegie Institution for Science,"
            " Carnegie Mellon University, Center for Astrophysics | Harvard &"
            " Smithsonian (CfA), the Chilean Participation Group, the French"
            " Participation Group, Instituto de Astrofísica de Canarias, The Johns"
            " Hopkins University, Kavli Institute for the Physics and Mathematics"
            " of the Universe (IPMU) / University of Tokyo, the Korean"
            " Participation Group, Lawrence Berkeley National Laboratory, Leibniz"
            " Institut für Astrophysik Potsdam (AIP), Max-Planck-Institut für"
            " Astronomie (MPIA Heidelberg), Max-Planck-Institut für Astrophysik"
            " (MPA Garching), Max-Planck-Institut für Extraterrestrische Physik"
            " (MPE), National Astronomical Observatories of China, New Mexico State"
            " University, New York University, University of Notre Dame,"
            " Observatório Nacional / MCTI, The Ohio State University, Pennsylvania"
            " State University, Shanghai Astronomical Observatory, United Kingdom"
            " Participation Group, Universidad Nacional Autónoma de México,"
            " University of Arizona, University of Colorado Boulder, University of"
            " Oxford, University of Portsmouth, University of Utah, University of"
            " Virginia, University of Washington, University of Wisconsin,"
            " Vanderbilt University, and Yale University."
        ),
        "citation": "Abdurro'uf et al. 2022, ApJS 259, 35; doi:10.3847/1538-4365/ac4414",
        "kind": CATALOGUE,
        "sources": ("sdss-dr17",),
    },
    {
        "name": "Galaxy groups within 3500 km/s",
        "organisation": "Kourkchi & Tully 2017",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJ/843/16",
        "citation": "Kourkchi & Tully 2017, ApJ 843, 16",
        "kind": CATALOGUE,
        "sources": ("kourkchi-tully-2017",),
    },
    {
        "name": "Galaxy groups: a 2MASS catalog",
        "organisation": "Tully 2015",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/AJ/149/171",
        "citation": "Tully 2015, AJ 149, 171",
        "kind": CATALOGUE,
        "sources": ("tully-2015",),
    },
    {
        "name": "Merging groups and clusters of galaxies from the SDSS data",
        "organisation": "Tempel et al. 2017",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/602/A100",
        "citation": "Tempel et al. 2017, A&A 602, A100; doi:10.1051/0004-6361/201730499",
        "kind": CATALOGUE,
        "sources": ("tempel-2017",),
    },
    {
        "name": "AllWISE Source Catalog",
        "organisation": "NASA/IPAC Infrared Science Archive",
        "source": "https://irsa.ipac.caltech.edu/Missions/wise.html",
        # The acknowledgements that WISE and IRSA ask for.
        "attribution": (
            "This publication makes use of data products from the Wide-field"
            " Infrared Survey Explorer, which is a joint project of the University"
            " of California, Los Angeles, and the Jet Propulsion"
            " Laboratory/California Institute of Technology, funded by the National"
            " Aeronautics and Space Administration. This research has made use of"
            " the NASA/IPAC Infrared Science Archive, which is funded by the"
            " National Aeronautics and Space Administration and operated by the"
            " California Institute of Technology."
        ),
        "citation": (
            "Wright et al. 2010, AJ 140, 1868; doi:10.1088/0004-6256/140/6/1868."
            " Cutri et al. 2013, Explanation of Products of the AllWISE Data"
            " Release; doi:10.26131/IRSA1"
        ),
        "kind": CATALOGUE,
        "sources": ("allwise",),
    },
    {
        "name": "S4G pipeline 4: multi-component decompositions (J/ApJS/219/4)",
        "organisation": "Salo et al. 2015",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJS/219/4",
        "citation": "Salo et al. 2015, ApJS 219, 4; doi:10.1088/0067-0049/219/1/4",
        "kind": CATALOGUE,
        "sources": ("salo-2015",),
    },
    {
        "name": "THINGS: tilted-ring model parameters (arXiv:0810.2100)",
        "organisation": "de Blok et al. 2008",
        "source": "https://arxiv.org/abs/0810.2100",
        "citation": "de Blok et al. 2008, AJ 136, 2648; doi:10.1088/0004-6256/136/6/2648",
        "kind": CATALOGUE,
        "sources": ("de-blok-2008",),
    },
    {
        "name": "LITTLE THINGS: tilted-ring parameters (J/AJ/149/180)",
        "organisation": "Oh et al. 2015",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/AJ/149/180",
        "citation": "Oh et al. 2015, AJ 149, 180; doi:10.1088/0004-6256/149/6/180",
        "kind": CATALOGUE,
        "sources": ("oh-2015",),
    },
    {
        "name": "Spin parity of spiral galaxies. I. (J/ApJ/886/133)",
        "organisation": "Iye et al. 2019",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJ/886/133",
        "citation": "Iye et al. 2019, ApJ 886, 133; doi:10.3847/1538-4357/ab4a18",
        "kind": CATALOGUE,
        "sources": ("iye-2019",),
    },
    {
        "name": "S4G galaxy morphologies in the CVRHS system (J/ApJS/217/32)",
        "organisation": "Buta et al. 2015",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJS/217/32",
        "citation": "Buta et al. 2015, ApJS 217, 32",
        "kind": CATALOGUE,
        "sources": ("buta-2015",),
    },
    {
        "name": "Catalogue of features in the S4G (J/A+A/582/A86)",
        "organisation": "Herrera-Endoqui et al. 2015",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/582/A86",
        "citation": "Herrera-Endoqui et al. 2015, A&A 582, A86",
        "kind": CATALOGUE,
        "sources": ("herrera-endoqui-2015",),
    },
    {
        "name": "Detailed morphology of 14,034 SDSS galaxies (J/ApJS/186/427)",
        "organisation": "Nair & Abraham 2010",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJS/186/427",
        "citation": "Nair & Abraham 2010, ApJS 186, 427",
        "kind": CATALOGUE,
        "sources": ("nair-abraham-2010",),
    },
    {
        "name": "Galaxy Zoo DESI: detailed morphology for 8.7M galaxies",
        "organisation": "Walmsley et al. 2023",
        "source": "https://zenodo.org/records/8360385",
        "license": "CC BY 4.0",
        "citation": "Walmsley et al. 2023, MNRAS 526, 4768",
        "kind": CATALOGUE,
        "sources": ("galaxy-zoo-desi",),
    },
    {
        "name": "Void galaxies in the nearby Universe (J/MNRAS/482/4329)",
        "organisation": "Pustilnik, Tepliakova & Makarov 2019",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/MNRAS/482/4329",
        "citation": "Pustilnik, Tepliakova & Makarov 2019, MNRAS 482, 4329",
        "kind": CATALOGUE,
        "sources": ("pustilnik-2019",),
    },
    {
        "name": (
            "DESIVAST: catalogues of low-redshift voids from the DESI DR1 Bright"
            " Galaxy Survey"
        ),
        "organisation": "Rincon et al. 2025",
        "source": "https://data.desi.lbl.gov/public/dr1/vac/dr1/desivast/v1.0/",
        "license": "CC BY 4.0",
        "attribution": _DESI_ACKNOWLEDGEMENT,
        "citation": "Rincon et al. 2025, ApJ 982, 38",
        "kind": CATALOGUE,
        "sources": ("desivast",),
    },
    {
        "name": "BASS DR2 AGN catalog and data (J/ApJS/261/2)",
        "organisation": "Koss et al. 2022",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJS/261/2",
        "license": "CC BY 4.0",
        "citation": "Koss et al. 2022, ApJS 261, 2",
        "kind": CATALOGUE,
        "sources": ("bass-dr2",),
    },
    {
        "name": "The online 3CRR catalogue",
        "organisation": "Laing, Riley & Longair 1983",
        "source": "https://3crr.extragalactic.info/",
        "citation": "Laing, Riley & Longair 1983, MNRAS 204, 151",
        "kind": CATALOGUE,
        "sources": ("3crr",),
    },
    {
        "name": (
            "The Fourth Catalog of Active Galactic Nuclei Detected by the Fermi"
            " Large Area Telescope, Data Release 3 (4LAC-DR3)"
        ),
        "organisation": "Ajello et al. 2022",
        "source": "https://fermi.gsfc.nasa.gov/ssc/data/access/lat/4LACDR3/",
        "license": "CC BY 4.0",
        "citation": "Ajello et al. 2022, ApJS 263, 24",
        "kind": CATALOGUE,
        "sources": ("fermi-4lac-dr3",),
    },
    {
        "name": "The Roma-BZCAT, 5th edition (VII/274)",
        "organisation": "Massaro et al. 2015",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/VII/274",
        "citation": "Massaro et al. 2015, Ap&SS 357, 75",
        "kind": CATALOGUE,
        "sources": ("roma-bzcat-5",),
    },
    {
        "name": (
            "Unification of the fundamental plane and supermassive black hole"
            " masses (J/ApJ/831/134)"
        ),
        "organisation": "van den Bosch 2016",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/ApJ/831/134",
        "citation": "van den Bosch 2016, ApJ 831, 134",
        "kind": CATALOGUE,
        "sources": ("van-den-bosch-2016",),
    },
    {
        "name": (
            "A multimission catalogue of ultraluminous X-ray source candidates"
            " (J/MNRAS/509/1587)"
        ),
        "organisation": "Walton et al. 2022",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/MNRAS/509/1587",
        "citation": "Walton et al. 2022, MNRAS 509, 1587",
        "kind": CATALOGUE,
        "sources": (WALTON_2022_ULX,),
    },
    {
        "name": "The AGN Black Hole Mass Database",
        "organisation": "Bentz & Katz 2015",
        "source": "http://www.astro.gsu.edu/AGNmass/",
        "citation": "Bentz & Katz 2015, PASP 127, 67",
        "kind": CATALOGUE,
        "sources": ("agn-black-hole-mass-database",),
    },
    {
        "name": "A Catalogue of Rich Clusters of Galaxies",
        "organisation": "Abell, Corwin & Olowin 1989",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/VII/110A",
        "citation": "Abell, Corwin & Olowin 1989, ApJS 70, 1",
        "kind": CATALOGUE,
        "sources": ("abell-aco",),
    },
    {
        "name": "MCXC-II: the Meta-Catalogue of X-ray detected Clusters of galaxies",
        "organisation": "Sadibekova et al. 2024",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/688/A187",
        "citation": "Sadibekova et al. 2024, A&A 688, A187",
        "kind": CATALOGUE,
        "sources": ("mcxc-ii",),
    },
    {
        "name": "Second Planck catalogue of Sunyaev-Zeldovich sources (PSZ2)",
        "organisation": "ESA and the Planck Collaboration",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/594/A27",
        "citation": "Planck Collaboration 2016, A&A 594, A27",
        "kind": CATALOGUE,
        "sources": ("planck-psz2",),
    },
    {
        "name": "The first eROSITA All-Sky Survey catalogue of galaxy clusters and groups",
        "organisation": "Bulbul et al. 2024",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/685/A106",
        "attribution": (
            "This work is based on data from eROSITA, the soft X-ray instrument"
            " aboard SRG, a joint Russian-German science mission supported by the"
            " Russian Space Agency (Roskosmos), in the interests of the Russian"
            " Academy of Sciences represented by its Space Research Institute"
            " (IKI), and the Deutsches Zentrum für Luft- und Raumfahrt (DLR)."
        ),
        "citation": "Bulbul et al. 2024, A&A 685, A106",
        "kind": CATALOGUE,
        "sources": ("erass1-clusters",),
    },
    {
        "name": "MSCC and SSCC, catalogues of superclusters of Abell clusters",
        "organisation": "Chow-Martínez et al. 2014",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/MNRAS/445/4073",
        "citation": "Chow-Martínez et al. 2014, MNRAS 445, 4073",
        "kind": CATALOGUE,
        "sources": ("mscc",),
    },
    {
        "name": "Superclusters of Abell and X-ray clusters",
        "organisation": "Einasto et al. 2001",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/AJ/122/2222",
        "citation": "Einasto et al. 2001, AJ 122, 2222",
        "kind": CATALOGUE,
        "sources": ("einasto-2001",),
    },
    # The globular clusters, and the distances of their pulsars.
    {**skycultures.BAUMGARDT, "sources": ("baumgardt", "atnf-psrcat")},
    # The member stars of the globular clusters.
    {
        "name": "Gaia EDR3 view on Galactic globular clusters",
        "organisation": "Vasiliev & Baumgardt 2021",
        "source": "https://zenodo.org/records/4891252",
        "license": "CC BY 4.0",
        "citation": "Vasiliev & Baumgardt 2021, MNRAS 505, 5978",
        "kind": CATALOGUE,
        "sources": ("baumgardt",),
    },
    {
        "name": "Catalog of Parameters for Milky Way Globular Clusters, 2010 edition",
        "organisation": "Harris 1996",
        "source": "https://physics.mcmaster.ca/~harris/mwgc.dat",
        "citation": "Harris 1996, AJ 112, 1487 (2010 edition)",
        "kind": CATALOGUE,
        "sources": ("harris",),
    },
    {
        "name": "The Unified Cluster Catalogue, version 260615",
        "organisation": "Perren et al. 2023",
        "source": "https://ucc.ar",
        "license": "CC BY 4.0",
        "citation": "Perren et al. 2023, MNRAS 526, 4107",
        "kind": CATALOGUE,
        "sources": ("ucc",),
    },
    {
        "name": "Montreal Open Clusters and Associations database (MOCAdb)",
        "organisation": "Gagné et al. 2026",
        "source": "https://mocadb.ca",
        "license": "CC BY 4.0",
        "citation": "Gagné et al. 2026, arXiv:2602.15695",
        "kind": CATALOGUE,
        "sources": ("mocadb",),
    },
    {
        "name": "A new Gaia census of OB associations within 1 kpc",
        "organisation": "Quintana et al. 2026",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/MNRAS/549/G853",
        "license": "CC BY 4.0",
        "citation": "Quintana et al. 2026, MNRAS 549, stag853",
        "kind": CATALOGUE,
        "sources": ("quintana",),
    },
    {
        "name": "OB associations and their origins",
        "organisation": "Wright 2020",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/other/NewAR/90.1549",
        "citation": "Wright 2020, New Astronomy Reviews 90, 101549",
        "kind": CATALOGUE,
        "sources": ("wright",),
    },
    {
        "name": "A general catalogue of extended objects in the Magellanic System",
        "organisation": "Bica et al. 2008",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/MNRAS/389/678",
        "citation": "Bica et al. 2008, MNRAS 389, 678",
        "kind": CATALOGUE,
        "sources": ("bica-2008",),
    },
    {
        "name": "An updated Small Magellanic Cloud and Magellanic Bridge catalog"
        " of star clusters, associations, and related objects",
        "organisation": "Bica et al. 2020",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/AJ/159/82",
        "citation": "Bica et al. 2020, AJ 159, 82",
        "kind": CATALOGUE,
        "sources": ("bica-2020",),
    },
    {
        "name": "Revised Bologna Catalogue of M31 globular clusters, V.5",
        "organisation": "Galleti et al. 2004",
        "source": "http://www.bo.astro.it/M31/",
        "citation": "Galleti et al. 2004, A&A 416, 917",
        "kind": CATALOGUE,
        "sources": ("bologna-rbc",),
    },
    {
        "name": "The outer halo globular cluster system of M31, the final PAndAS"
        " catalogue",
        "organisation": "Huxor et al. 2014",
        "source": "https://arxiv.org/abs/1404.5807",
        "citation": "Huxor et al. 2014, MNRAS 442, 2165",
        "kind": CATALOGUE,
        "sources": ("huxor",),
    },
    # The flow model of the redshift distances. No value of its grid is served.
    {
        "name": "2M++ density and peculiar velocity fields",
        "organisation": "Carrick et al. 2015",
        "source": "https://cosmicflows.iap.fr/download/",
        "citation": "Carrick et al. 2015, MNRAS 450, 317",
        "kind": CATALOGUE,
        "objects": [census.GALAXY, census.GROUP],
    },
    # The white-dwarf catalogues.
    {
        "name": "A catalogue of white dwarfs in Gaia EDR3 (J/MNRAS/508/3877)",
        "organisation": "Gentile Fusillo et al. 2021",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/MNRAS/508/3877",
        "citation": "Gentile Fusillo et al. 2021, MNRAS 508, 3877",
        "kind": CATALOGUE,
        "sources": ("gentile-fusillo-2021",),
    },
    {
        "name": "The 40 pc sample of white dwarfs from Gaia",
        "organisation": "O'Brien et al. 2024",
        "source": obrien_white_dwarfs.TERMS["terms_url"],
        "license": "CC BY 4.0",
        "citation": obrien_white_dwarfs.TERMS["citation"],
        "kind": CATALOGUE,
        "sources": ("obrien-2024",),
    },
    {
        "name": "The DESI DR1 white dwarf catalogue",
        "organisation": "Swan et al. 2026",
        "source": "https://cygnus.astro.warwick.ac.uk/phsdaj/WhiteDwarfs/",
        "citation": "Swan et al. 2026, MNRAS, arXiv:2609.04314",
        "kind": CATALOGUE,
        "sources": ("desi-dr1-white-dwarfs",),
    },
    {
        "name": (
            "White dwarfs classified and parameterized from Gaia XP spectra"
            " (J/A+A/682/A5)"
        ),
        "organisation": "Vincent et al. 2024",
        "source": "https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/682/A5",
        "citation": "Vincent et al. 2024, A&A 682, A5",
        "kind": CATALOGUE,
        "sources": ("vincent-2024",),
    },
    # One credit for every paper of the literature table and of the X-ray
    # binaries of other galaxies. Each star's page cites the paper of its
    # value.
    {
        "name": "Published papers",
        "organisation": "Cited on each star's page",
        "source": LITERATURE_URL,
        "kind": PAPER,
        "sources": ("literature", XRB_PAPERS),
    },
    {
        "name": "IAU Catalog of Star Names",
        "organisation": "IAU Working Group on Star Names",
        "source": IAU_URL,
        "kind": CATALOGUE,
        "sources": ("iau-wgsn",),
    },
    {
        "name": "Wikidata",
        "organisation": "Wikidata contributors",
        "source": "https://www.wikidata.org/",
        "license": "CC0 1.0",
        "kind": CATALOGUE,
        "objects": [
            census.STAR,
            census.STAR_SYSTEM,
            census.GALAXY,
            census.STAR_CLUSTER,
            census.GROUP,
        ],
    },
)


@dataclass(frozen=True)
class Layout:
    root: Path

    @property
    def live(self) -> Path:
        return self.root / "v1" / "x"

    @property
    def staging(self) -> Path:
        return self.root / "v1" / ".x-staging"

    @property
    def images(self) -> Path:
        """The galaxies' level-2 images, baked apart; the swap never touches it."""
        return self.root / "v1" / IMAGE_TREE

    @property
    def old(self) -> Path:
        return self.root / "v1" / ".x-old"

    @property
    def scratch(self) -> Path:
        """Files that the build writes and reads back, none of them a file of
        the export. The served root may be a network mount, so its scratch is
        on local disk. Another root keeps its own, as two roots may be
        exported at once."""
        if self.root.resolve() == TILES_DIR.resolve():
            return EXTRASOLAR_SCRATCH_DIR
        return self.root / ".build"

    @property
    def pending(self) -> Path:
        """The files of the tables and trees until their tokens are known
        (`_publish`), on local disk as `scratch` is."""
        return self.scratch.with_name(f"{self.scratch.name}-pending")

    @property
    def lock(self) -> Path:
        return self.root / swap.LOCK_FILE


@contextmanager
def _read_registry(root: Path) -> Generator[Registry]:
    """The registry under its reader lock. An error of `reader` refuses the export."""
    with ExitStack() as stack:
        try:
            registry = stack.enter_context(Registry(root).reader())
        except RegistryError as error:
            raise ExportRefused(str(error)) from None
        yield registry


@contextmanager
def served(root: Path) -> Generator[None]:
    """Read access to the served export below `root`: an export that starts
    meanwhile refuses, and one that runs is waited for, so none swaps the
    files under the reader."""
    lock = Layout(root).lock
    if not root.exists():
        yield
        return
    with lock.open("a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_SH)
        yield


@contextmanager
def _pool(workers: int) -> Generator[ProcessPoolExecutor | None]:
    if workers <= 1:
        yield None
        return
    # spawn: the parent holds Arrow threads.
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(workers, mp_context=context) as pool:
        yield pool


def _released[J, R](task: Callable[[J], R], job: J) -> R:
    """`task(job)`, then the Arrow memory that it freed back to the system:
    Arrow's pool keeps it, and a worker would hold the peak of its largest job."""
    try:
        return task(job)
    finally:
        pa.default_memory_pool().release_unused()


def _run[J, R](
    workers: int,
    task: Callable[[J], R],
    jobs: list[J],
    label: str,
    rows: list[int] | None = None,
) -> list[R]:
    """`task` over `jobs` in worker processes, results in job order. `rows`
    gives the rows that each job holds: the jobs that run together hold at
    most ROWS_IN_FLIGHT, or are one job."""
    started = time.monotonic()
    weights = rows or [0] * len(jobs)
    results: dict[int, R] = {}
    step = max(1, len(jobs) // 10)

    def finish(index: int, result: R) -> None:
        results[index] = result
        if len(results) % step == 0 or len(results) == len(jobs):
            logger.info(
                "%s: %d of %d, %.0f s",
                label,
                len(results),
                len(jobs),
                time.monotonic() - started,
            )

    with _pool(workers) as pool:
        if pool is None:
            for index, job in enumerate(jobs):
                finish(index, task(job))
        else:
            running: dict[Future, int] = {}
            held = 0

            def wait_one() -> None:
                nonlocal held
                done, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in done:
                    index = running.pop(future)
                    held -= weights[index]
                    finish(index, future.result())

            for index, job in enumerate(jobs):
                while running and (
                    len(running) == workers or held + weights[index] > ROWS_IN_FLIGHT
                ):
                    wait_one()
                running[pool.submit(partial(_released, task), job)] = index
                held += weights[index]
            while running:
                wait_one()
    return [results[index] for index in range(len(jobs))]


def _previous(layout: Layout) -> tuple[Split | None, int]:
    """The Metadata split table of the served export, and the last registry
    ingest whose deleted links it leaves out."""
    path = layout.live / METADATA_FILE
    if not path.exists():
        return None, 0
    metadata = json.loads(path.read_text())
    if metadata["format"] != container.VERSION:
        raise ExportRefused(
            f"the served export has format {metadata['format']}; this code reads"
            f" {container.VERSION}"
        )
    path = layout.live / metadata["tables"][METADATA.slug]["split"]
    split = Split.from_bits(container.read(path).numpy("split"), str(path))
    # An export without the `deletes` mark, deployed ones included, can serve
    # any deleted link.
    registry = metadata["registry"]
    return split, registry["ingest"] if registry.get("deletes") else 0


def _previous_paths(split: Split, regions: tuple[int, ...]) -> tuple[str, ...]:
    low = regions[0] << REGION_SHIFT
    high = (regions[-1] + 1) << REGION_SHIFT
    first, last = split.leaf_of(np.array([low, high - 1]))
    return tuple(
        tiles.tile_path(METADATA.slug, int(split.level[k]), int(split.pixel[k]))
        for k in range(int(first), int(last) + 1)
    )


def _count_job(job: tuple[Registry, str, int, Path | None]) -> np.ndarray:
    return tiles.region_counts(*job)


@dataclass
class TableResult:
    slug: str
    split: Split
    files: list[Written]
    rows: int


def _build_tables(
    registry: Registry,
    layout: Layout,
    workers: int,
    previous: Split | None,
    deleted_since: int,
    problems: Problems,
    refs: systems.Refs,
    named: np.ndarray,
    rows_dirs: dict[str, Path],
    computed_dirs: dict[str, Path],
    families_dir: Path,
) -> tuple[list[TableResult], tiles.FamilyStars, tiles.GalaxyKinds, pa.Table]:
    """The record tiles of every table, the stars of each family, the
    galaxies of each galaxy family, and the names of the IDs `named`. `refs`
    are the IDs of the system trees, which the Metadata tiles check.
    `rows_dirs` holds the scratch files of each export table, `computed_dirs`
    those of a table's computed columns, and `families_dir` the family masks
    of the Point source rows."""
    results = []
    family_stars = tiles.FamilyStars(np.zeros((2, len(FAMILIES)), np.int64), {})
    galaxy_kinds = tiles.GalaxyKinds(
        np.zeros((2, len(galaxy_families.FAMILIES)), np.int64), {}
    )
    names = [METADATA.schema.empty_table().select(tiles.NAME_COLUMNS)]
    # The export tables' rows come from the registry's, so they hold no other region.
    held = registry.regions()
    for table in (METADATA, *TABLES, *tiles.EXPORT_TABLES):
        slug = table.slug
        rows_dir = rows_dirs.get(slug)
        jobs = [(registry, slug, region, rows_dir) for region in held]
        counts = np.zeros(REGION_COUNT << REGION_SHIFT, np.int64)
        for region, found in zip(
            held, _run(workers, _count_job, jobs, f"{slug}: cell counts"), strict=True
        ):
            counts[region << REGION_SHIFT : (region + 1) << REGION_SHIFT] = found
        split = Split.build(counts, MAX_ROWS[slug])
        logger.info(
            "%s: %d tiles from %d split bits", slug, split.level.size, split.bits.size
        )
        split_file = container.write(
            layout.pending, f"{slug}/{tiles.SPLIT_FILE}", split.payload()
        )
        units = tiles.units(split)
        metadata = slug == METADATA.slug
        regions = [unit.regions for unit in units]
        unit_refs = (
            systems.refs_by_unit(refs, regions) if metadata else [None] * len(units)
        )
        unit_names = (
            [named[at] for at in systems.unit_positions(named, regions)]
            if metadata
            else [None] * len(units)
        )
        unit_jobs = [
            UnitJob(
                registry,
                slug,
                unit,
                layout.pending,
                None
                if previous is None or not metadata
                else Previous(
                    layout.live,
                    _previous_paths(previous, unit.regions),
                    deleted_since,
                ),
                None if found is None else partial(systems.check_metadata, found),
                ids,
                rows_dir,
                layout.scratch if metadata else None,
                computed_dirs.get(slug),
                families_dir if metadata else None,
            )
            for unit, found, ids in zip(units, unit_refs, unit_names, strict=True)
        ]
        by_region = counts.reshape(REGION_COUNT, -1).sum(axis=1)
        unit_rows = [int(by_region[list(unit.regions)].sum()) for unit in units]
        built = _run(workers, tiles.build_unit, unit_jobs, f"{slug}: tiles", unit_rows)
        files = [split_file]
        rows = dropped = 0
        for result in built:
            files += result.files
            rows += result.rows
            dropped += result.dropped_aliases
            problems.update(result.problems)
            if result.family_stars is not None:
                family_stars = family_stars.merge(result.family_stars)
            if result.galaxy_kinds is not None:
                galaxy_kinds = galaxy_kinds.merge(result.galaxy_kinds)
            if result.names is not None:
                names.append(result.names)
        if dropped:
            logger.warning("%s: %d aliases without a live end left out", slug, dropped)
        results.append(TableResult(slug, split, files, rows))
    logger.info(
        "Family lists: %d held stars of a star family have no magnitude, left out"
        " of its lists",
        family_stars.unranked,
    )
    return results, family_stars, galaxy_kinds, pa.concat_tables(names)


@dataclass
class TreeResult:
    tree: render.TreeShape
    nodes: list[render.Node]
    files: list[Written]
    counts: Counter


def _build_tree[J](
    layout: Layout,
    workers: int,
    tree: render.TreeShape,
    scratch: Path,
    rows: Callable[[J], tuple[int, Counter]],
    jobs: list[J],
    weights: list[int],
) -> TreeResult:
    """A render tree. `rows` writes the render rows of a job's region to
    `scratch`, and `weights` gives the rows that each job holds. The planets
    and the name trees read the rows of `mw` there."""
    counts: Counter = Counter()
    regions = []
    for region, region_counts in _run(
        workers, rows, jobs, f"{tree.name} rows", weights
    ):
        regions.append(region)
        counts.update(region_counts)
    return _tree_nodes(layout, workers, tree, scratch, regions, counts)


def _tree_nodes(
    layout: Layout,
    workers: int,
    tree: render.TreeShape,
    scratch: Path,
    regions: list[int],
    counts: Counter,
) -> TreeResult:
    """The nodes and files of a tree whose rows are in `scratch`."""
    for reason, count in counts.items():
        logger.info("%s rows: %s %d", tree.name, reason, count)

    started = time.monotonic()
    sizes = [
        np.load(render.scratch_file(scratch, r, "key"), mmap_mode="r").size
        for r in regions
    ]
    shapes = bool(tree.shape_columns)
    keys = np.empty(sum(sizes), np.uint64)
    ranges = np.empty(sum(sizes), np.float32)
    reach = np.empty(sum(sizes), np.float32) if shapes else None
    at = 0
    for region, size in zip(regions, sizes, strict=True):
        keys[at : at + size] = np.load(render.scratch_file(scratch, region, "key"))
        ranges[at : at + size] = np.load(render.scratch_file(scratch, region, "range"))
        if reach is not None:
            reach[at : at + size] = np.load(
                render.scratch_file(scratch, region, "reach")
            )
        at += size
    node_of, nodes = render.assign(tree, keys, ranges, reach)
    del keys, ranges, reach
    at = 0
    for region, size in zip(regions, sizes, strict=True):
        np.save(render.scratch_file(scratch, region, "node"), node_of[at : at + size])
        at += size
    del node_of
    logger.info(
        "%s tree: %d nodes, depth %d, %.0f s",
        tree.name,
        len(nodes),
        max(node.depth for node in nodes) if nodes else 0,
        time.monotonic() - started,
    )

    groups = render.batches(nodes) if nodes else []
    edges = tuple([group.start for group in groups] + [len(nodes)])
    split_jobs = [render.SplitJob(scratch, r, edges, tree.arrays) for r in regions]
    _run(workers, render.split_region, split_jobs, f"{tree.name} batches")
    batch_jobs = [
        render.BatchJob(
            tree,
            scratch,
            b,
            layout.pending,
            group.start,
            tuple(nodes[i] for i in group),
        )
        for b, group in enumerate(groups)
    ]
    files = [
        item
        for written in _run(
            workers, render.build_batch, batch_jobs, f"{tree.name} nodes"
        )
        for item in written
    ]
    return TreeResult(tree, nodes, files, counts)


def _build_label_trees(
    registry: Registry,
    layout: Layout,
    workers: int,
    trees: list[tuple[render.TreeShape, Path, dict[str, int]]],
) -> list[TreeResult]:
    """The name trees (`labels.py`). Each item of `trees` is a name tree, the
    scratch of its built render tree, with the render node of each row, and
    the classes of that tree."""
    names = layout.scratch / "label-names"
    job_trees = tuple(
        (tree, rows, layout.scratch / tree.name) for tree, rows, _ in trees
    )
    jobs = [
        labels.NamesJob(registry, region, job_trees, names)
        for region in registry.table_regions(METADATA.slug)
    ]
    found = _run(workers, labels.region_names, jobs, "label names")
    out = []
    for k, (tree, _, classes) in enumerate(trees):
        scratch = layout.scratch / tree.name
        regions, counts = labels.write_rows(tree, scratch, names, classes)
        for region_counts in found:
            counts.update(region_counts[k])
        out.append(_tree_nodes(layout, workers, tree, scratch, regions, counts))
    return out


# Threads that write the files to staging, each mostly waiting on the NAS.
PUBLISH_THREADS = 32
PUBLISH_CHUNK = 500


def _publish(
    pending: Path, staging: Path, groups: dict[str, list[Written]]
) -> dict[str, str]:
    """Write the files of each group from `pending` to `staging` with the
    group's token in them, and remove `pending`. Returns the tokens."""
    tokens = {name: container.token_of(files) for name, files in groups.items()}
    chunks = [
        (tokens[name], files[at : at + PUBLISH_CHUNK])
        for name, files in groups.items()
        for at in range(0, len(files), PUBLISH_CHUNK)
    ]
    for parent in sorted(
        {Path(item.path).parent for files in groups.values() for item in files}
    ):
        (staging / parent).mkdir(parents=True, exist_ok=True)

    def place(chunk: tuple[str, list[Written]]) -> None:
        token, files = chunk
        for item in files:
            container.place(pending, staging, item, token)

    started = time.monotonic()
    step = max(1, len(chunks) // 10)
    with ThreadPoolExecutor(PUBLISH_THREADS) as pool:
        for done, _ in enumerate(pool.map(place, chunks), 1):
            if done % step == 0 or done == len(chunks):
                logger.info(
                    "tokens: %d of %d, %.0f s",
                    done,
                    len(chunks),
                    time.monotonic() - started,
                )
    shutil.rmtree(pending)
    return tokens


def _sizes(files: list[Written]) -> dict:
    sizes = np.array([item.size for item in files], np.int64)
    rows = np.array([item.rows for item in files], np.int64)
    return {
        "files": int(sizes.size),
        "bytes": int(sizes.sum()),
        "median_bytes": int(np.median(sizes)) if sizes.size else 0,
        "p90_bytes": int(np.percentile(sizes, 90)) if sizes.size else 0,
        "p95_bytes": int(np.percentile(sizes, 95)) if sizes.size else 0,
        "max_bytes": int(sizes.max()) if sizes.size else 0,
        "median_rows": int(np.median(rows)) if rows.size else 0,
    }


@dataclass(frozen=True)
class TreeInfo:
    """What `metadata.json` says of a tree beside its shape and nodes."""

    # None for a tree whose ranges a client does not scale.
    range_limit_mag: float | None
    units: str
    frame: str
    classes: dict[str, int]
    distribution: str


def mw_tree_info() -> TreeInfo:
    """The Milky Way tree places the stars and the rows of Population."""
    return TreeInfo(
        render.RANGE_LIMIT_MAG,
        "pc",
        FRAME,
        dict(render.CLASSES),
        combined(DISTRIBUTION, table_distribution(POPULATION.slug)),
    )


def galaxy_tree_info() -> TreeInfo:
    return TreeInfo(
        render.RANGE_LIMIT_MAG,
        galaxy_tree.UNITS,
        galaxy_tree.FRAME,
        dict(galaxy_tree.CLASSES),
        galaxy_tree_distribution(),
    )


def nebula_tree_info(tree: render.TreeShape) -> TreeInfo:
    """A nebula tree places the rows of Extended. Its ranges are distances."""
    gx = tree.name == nebulae.GX_TREE.name
    units = galaxy_tree.UNITS if gx else "pc"
    frame = galaxy_tree.FRAME if gx else FRAME
    return TreeInfo(
        None,
        units,
        frame,
        dict(nebulae.CLASS_NAMES),
        table_distribution(EXTENDED.slug),
    )


def label_tree_info(tree: render.TreeShape) -> TreeInfo:
    """A name tree places the rows of its render tree with their Metadata
    names. Its rows have no class."""
    gx = tree.name == labels.GX_TREE.name
    info = galaxy_tree_info() if gx else mw_tree_info()
    return replace(
        info,
        classes={},
        distribution=skycultures.combined(
            info.distribution, table_distribution(METADATA.slug)
        ),
    )


def _tree_entry(result: TreeResult, tokens: dict[str, str], info: TreeInfo) -> dict:
    """A tree with no ID columns has no ID files, and one with no classes no
    `classes`."""
    tree, nodes = result.tree, result.nodes
    ids = {"ids": render.ids_path(tree, "{name}")} if tree.id_columns else {}
    entry = {
        "token": tokens[tree.name],
        "root": render.node_path(tree, "r"),
        "node": render.node_path(tree, "{name}"),
        **ids,
        "centre": list(tree.centre),
        "half_size": tree.half_size,
        "offsets": tree.offsets,
        "node_rows": tree.node_rows,
        "range_limit_mag": info.range_limit_mag,
        "units": info.units,
        "frame": info.frame,
        **({"classes": info.classes} if info.classes else {}),
        "nodes": len(nodes),
        "depth": max((node.depth for node in nodes), default=0),
        "rows": sum(node.rows for node in nodes),
        "columns": [{"name": name, "type": kind} for name, kind in tree.columns],
        **(
            {
                "id_columns": [
                    {"name": name, "type": kind} for name, kind in tree.id_columns
                ]
            }
            if tree.id_columns
            else {}
        ),
        "distribution": info.distribution,
    } | _shape_entry(tree)
    if info.range_limit_mag is None:
        del entry["range_limit_mag"]
    return entry


def _shape_entry(tree: render.TreeShape) -> dict:
    """The shape files of a tree that has them."""
    if not tree.shape_columns:
        return {}
    return {
        "shape": render.shape_path(tree, "{name}"),
        "shape_columns": [
            {"name": name, "type": kind} for name, kind in tree.shape_columns
        ],
        "shape_pixel": tree.shape_pixel,
    }


def _image_entry(maps: dict[str, np.ndarray]) -> dict:
    """The galaxy tree's level-2 images, where the image tree has cards: the
    tier of each galaxy's that is not `open`, the finest texel of each
    coarser than TEXEL_ARCSEC, and the view table of each card with dust, so
    that a client knows them before it loads an image. The tables are in
    the order of their IDs, which the shape rows' `dust_view` counts."""
    if not len(maps["id"]):
        return {}
    ids = [str(i) for i in maps["id"]]
    texels = [round(float(t), 5) for t in maps["texel_arcsec"]]
    return {
        "image": {
            "tree": IMAGE_TREE,
            "card": images.CARD_PATH,
            "map": images.MAP_PATH,
            "hero": images.HERO_PATH,
            "token": str(maps["token"][0]),
            # Clients that gate every card on one tier read this one.
            "distribution": combined(*maps["distribution"]),
            "tiers": {
                i: str(t) for i, t in zip(ids, maps["distribution"]) if t != OPEN
            },
            "texels": {i: t for i, t in zip(ids, texels) if t > images.TEXEL_ARCSEC},
            "dust": {i: v for i, v in zip(ids, maps["view"]) if v is not None},
        }
    }


def _tree_bytes(
    mw: TreeResult,
    galaxies: TreeResult,
    label_trees: list[TreeResult],
    nebula_trees: list[TreeResult],
) -> Counter[str]:
    """The bytes of the trees by census kind. A tree splits by its rows of
    each class, a name tree by those of its render tree. The nebula trees
    hold nebulae only."""
    out: Counter[str] = Counter()
    mw_label, gx_label = label_trees
    for result, classes in (
        (mw, render.CLASSES),
        (galaxies, galaxy_tree.CLASSES),
        (mw_label, render.CLASSES),
        (gx_label, galaxy_tree.CLASSES),
    ):
        size = sum(f.size for f in result.files)
        rows = {kind: result.counts[f"rendered: {kind}"] for kind in classes}
        for kind, n in rows.items():
            if n:
                out[kind] += round(size * n / sum(rows.values()))
    out[census.NEBULA] += sum(f.size for r in nebula_trees for f in r.files)
    return out


def _served(credit: dict, objects: dict[str, dict]) -> dict:
    """The credit as `metadata.json` lists it. `objects` holds the kinds of
    object that it serves: for a catalogue, the kinds of the census that
    count one of its `sources`."""
    served = {key: value for key, value in credit.items() if key != "sources"}
    if "sources" in credit:
        served["objects"] = census.kinds(objects, credit["sources"])
    return served


def _metadata(
    registry: Registry,
    tables_built: list[TableResult],
    family_counts: np.ndarray,
    galaxy_counts: np.ndarray,
    mw: TreeResult,
    galaxies: TreeResult,
    label_trees: list[TreeResult],
    nebula_trees: list[TreeResult],
    tokens: dict[str, str],
    cultures: skycultures.Result | None,
    planet_files: planets.Result | None,
    counted: census.Census,
    index_entry: dict,
    index_bytes: int,
    interior_credits: list[dict],
    home: int | None,
    maps: dict[str, np.ndarray],
    shape_files: shapes.Result,
) -> dict:
    tables_out = {}
    for result in tables_built:
        table = tiles.table_def(result.slug)
        tables_out[result.slug] = {
            "number": table.number,
            "token": tokens[result.slug],
            "split": f"{result.slug}/{tiles.SPLIT_FILE}",
            "tile": f"{result.slug}/{{level}}/{{pixel}}.bin.gz",
            "max_rows": MAX_ROWS[result.slug],
            "rows": result.rows,
            "tiles": int(result.split.level.size),
            "columns": [
                {"name": name, "type": kind} for name, kind in tiles.column_types(table)
            ],
            "distribution": table_distribution(result.slug),
        }
    trees = {render.MW.name: _tree_entry(mw, tokens, mw_tree_info())}
    if galaxies.nodes:
        trees[galaxy_tree.TREE.name] = _tree_entry(
            galaxies, tokens, galaxy_tree_info()
        ) | _image_entry(maps)
    for result in label_trees:
        if result.nodes:
            info = label_tree_info(result.tree)
            trees[result.tree.name] = _tree_entry(result, tokens, info) | {
                "ranks": dict(labels.RANKS)
            }
    for result in nebula_trees:
        if result.nodes:
            info = nebula_tree_info(result.tree)
            trees[result.tree.name] = _tree_entry(result, tokens, info)
    metadata = {
        "format": container.VERSION,
        "exported": datetime.now(UTC).isoformat(timespec="seconds"),
        # `deletes`: the ingest recorded its deleted links, as did each one
        # after it, so the next export excuses only later deletions.
        "registry": {
            "ingest": registry.last_ingest,
            "host": registry.manifest["host"],
            "deletes": registry.ingests[-1].get("deletes", False),
        },
        "tables": tables_out,
        "trees": trees,
        **{
            column: [
                {
                    "slug": slug,
                    "wikidata": list(STAR_FAMILY_PAGES[slug]),
                    "parents": list(PARENTS.get(slug, ())),
                    "published": int(family_counts[0, FAMILIES.index(slug)]),
                    "estimated": int(family_counts[1, FAMILIES.index(slug)]),
                }
                for slug in TREES[root]
            ]
            for root, column in MASK_COLUMNS.items()
        },
        "objects": census.with_bytes(
            counted,
            {r.slug: sum(f.size for f in r.files) for r in tables_built},
            _tree_bytes(mw, galaxies, label_trees, nebula_trees)
            + Counter({census.NEBULA: shape_files.entry["bytes"]}),
            0 if planet_files is None else sum(f.size for f in planet_files.files),
            index_bytes,
        ),
        "credits": [
            *CREDITS,
            # The Interior table is the stars'.
            *({**credit, "objects": [census.STAR]} for credit in interior_credits),
            *nebula_credits(),
            # The shapes and the works of their light are the nebulae's.
            *({**credit, "objects": [census.NEBULA]} for credit in shape_files.credits),
        ],
        shapes.SECTION: {
            **shape_files.entry,
            "distribution": shape_distribution(shape_files),
        },
    }
    metadata["galaxy_families"] = [
        {
            "slug": slug,
            "wikidata": list(galaxy_families.GALAXY_FAMILY_PAGES.get(slug, ())),
            "parents": list(galaxy_families.PARENTS.get(slug, ())),
            "published": int(galaxy_counts[0, bit]),
            "estimated": int(galaxy_counts[1, bit]),
            "page": slug in galaxy_families.GALAXY_FAMILY_PAGES,
        }
        for bit, slug in enumerate(galaxy_families.FAMILIES)
    ]
    # No estimate puts a nebula in a family.
    metadata["nebula_families"] = [
        {
            "slug": slug,
            "wikidata": list(nebula_families.NEBULA_FAMILY_PAGES[slug]),
            "parents": list(nebula_families.PARENTS.get(slug, ())),
            "published": int(count),
            "estimated": 0,
        }
        for slug, count in zip(
            nebula_families.FAMILIES, shape_files.family_counts, strict=True
        )
    ]
    # A page of a star finds the galaxy above it here: no row names it.
    if home is not None:
        metadata["home_galaxy"] = home
    if cultures is not None:
        metadata[skycultures.TABLE] = {**cultures.entry, "frame": FRAME}
    if planet_files is not None:
        entry = dict(planet_files.entry)
        # The planet catalogues also fill the host rows of Point source.
        metadata["credits"] += entry.pop("credits")
        metadata[planets.SECTION] = {
            **entry,
            "frame": FRAME,
            "distribution": DISTRIBUTION,
        }
    metadata[system_index.SECTION] = {**index_entry, "distribution": DISTRIBUTION}
    metadata["credits"] = classified(
        _served(credit, metadata["objects"]) for credit in metadata["credits"]
    )
    return metadata


def _family_lists(brightest: dict[int, list[tiles.Listed]]) -> dict:
    """The content of FAMILIES_FILE."""
    return {
        "brightest": {
            FAMILIES[bit]: [{"id": id_, "name": name} for _, _, id_, name in stars]
            for bit, stars in sorted(brightest.items())
        }
    }


def _galaxy_family_lists(brightest: dict[int, list[tiles.ListedGalaxy]]) -> dict:
    """The content of GALAXY_FAMILIES_FILE."""
    return {
        "brightest": {
            galaxy_families.FAMILIES[bit]: [
                {"id": id_, "name": name} for _, id_, name in galaxies
            ]
            for bit, galaxies in sorted(brightest.items())
        }
    }


@dataclass
class Built:
    tables: list[TableResult]
    tree: TreeResult
    galaxies: TreeResult
    # `mw/label`, then `gx/label`.
    label_trees: list[TreeResult]
    nebula_trees: list[TreeResult]
    shape_files: list[Written]
    cultures: skycultures.Result | None
    planet_files: planets.Result | None
    tokens: dict[str, str]
    # The nodes, members and trees of the System table.
    systems: dict[str, int]
    family_stars: tiles.FamilyStars
    galaxy_kinds: tiles.GalaxyKinds
    index_file: Written
    # The section of the system index in METADATA_FILE.
    index_entry: dict


def _home_galaxy(registry: Registry) -> int | None:
    """`home_galaxy` of the registry. A galaxy that moved refuses the export."""
    try:
        return home_galaxy(registry)
    except GalaxyMoved as error:
        raise ExportRefused(f"{error}; the served export is unchanged") from None


def _refuse(problems: Problems) -> None:
    if problems:
        for line in problems.lines():
            logger.error("check failed: %s", line)
        raise ExportRefused(
            "the checks failed, the served export is unchanged:\n"
            + "\n".join(problems.lines())
        )


def _export(
    registry: Registry, layout: Layout, workers: int, cultures_dir: Path | None
) -> Built:
    """Build into staging, check, and swap. Removes staging on a failure."""
    swap.recover(
        layout.live, layout.old, (layout.staging, layout.scratch, layout.pending)
    )
    stale = skycultures.check(registry, cultures_dir or skycultures.CULTURES_DIR)
    if stale is not None:
        raise ExportRefused(stale)
    previous, deleted_since = _previous(layout)
    if previous is None:
        logger.info("no export at %s: nothing to compare with", layout.live)
    try:
        trees = systems.Systems.read(
            registry, lambda task, jobs, label: _run(workers, task, jobs, label)
        )
        system_counts = trees.counts()
        for name, count in system_counts.items():
            logger.info("systems: %s %d", name, count)
        # Before the tiles, which take the longest.
        _refuse(trees.check())
        home = _home_galaxy(registry)
        refs = trees.refs()
        planet_rows = planets.read_planets(registry)
        planet_keys = (
            np.zeros(0, np.int64)
            if planet_rows is None
            else np.unique(planet_rows["system"].to_numpy())
        )
        listed = system_index.listed(trees, planet_keys)
        del trees
        interior_dir = layout.scratch / interior_schema.SLUG
        surface_dir = layout.scratch / surface.SCRATCH
        families_dir = layout.scratch / interiors.FAMILIES_SCRATCH
        shape_dir = layout.scratch / shapes.SECTION
        shape_files = shapes.build(
            registry, layout.staging, shape_dir, shape_build.fitted(catalogued=True)
        )
        for reason, count in sorted(shape_files.counts.items()):
            logger.info("shapes: %s %d", reason, count)
        interior_counts = interiors.write_rows(
            registry,
            interior_dir,
            surface_dir,
            families_dir,
            partial(_run, workers),
        )
        problems = Problems()
        built, family_stars, galaxy_kinds, names = _build_tables(
            registry,
            layout,
            workers,
            previous,
            deleted_since,
            problems,
            refs,
            listed.ids,
            {interior_schema.SLUG: interior_dir},
            {POINT_SOURCE.slug: surface_dir, EXTENDED.slug: shape_dir},
            families_dir,
        )
        del refs
        _refuse(problems)
        hidden = planets.hidden_stars(planet_rows)
        star_jobs = [
            render.RowsJob(registry, region, layout.scratch, hidden, surface_dir, home)
            for region in sorted(
                {
                    *registry.table_regions(POINT_SOURCE.slug),
                    *registry.table_regions(POPULATION.slug),
                }
            )
        ]
        point_rows = registry.table_rows(POINT_SOURCE.slug)
        tree = _build_tree(
            layout,
            workers,
            render.MW,
            layout.scratch,
            render.region_rows,
            star_jobs,
            [point_rows.get(job.region, 0) for job in star_jobs],
        )
        galaxy_scratch = layout.scratch / galaxy_tree.TREE.name
        galaxy_rows = registry.table_rows(REDSHIFT.slug)
        maps = images.summaries(layout.images)
        logger.info("galaxy maps: %d", len(maps["id"]))
        galaxy_jobs = [
            galaxy_tree.RowsJob(registry, region, galaxy_scratch, home, maps)
            for region in galaxy_tree.regions(registry)
        ]
        galaxies = _build_tree(
            layout,
            workers,
            galaxy_tree.TREE,
            galaxy_scratch,
            galaxy_tree.region_rows,
            galaxy_jobs,
            [galaxy_rows.get(job.region, 0) for job in galaxy_jobs],
        )
        label_trees = _build_label_trees(
            registry,
            layout,
            workers,
            [
                (labels.MW_TREE, layout.scratch, render.CLASSES),
                (labels.GX_TREE, galaxy_scratch, galaxy_tree.CLASSES),
            ],
        )
        nebula_rows = registry.table_rows(EXTENDED.slug)
        nebula_trees = []
        for nebula_tree in (nebulae.MW_TREE, nebulae.GX_TREE):
            nebula_scratch = layout.scratch / nebula_tree.name
            nebula_jobs = [
                nebulae.RowsJob(registry, region, nebula_scratch, home, nebula_tree)
                for region in sorted(registry.table_regions(EXTENDED.slug))
            ]
            nebula_trees.append(
                _build_tree(
                    layout,
                    workers,
                    nebula_tree,
                    nebula_scratch,
                    nebulae.region_rows,
                    nebula_jobs,
                    [nebula_rows.get(job.region, 0) for job in nebula_jobs],
                )
            )
        wikidata = WikidataEntityCache()
        planet_files = planets.build(
            registry,
            layout.staging,
            layout.scratch,
            lambda task, jobs, label: _run(workers, task, jobs, label),
            layout.live,
            planet_host_pages(registry, wikidata),
            TextureLayers.load(TEXTURES_ROOT),
        )
        shutil.rmtree(layout.scratch)
        if planet_files is not None:
            _refuse(planet_files.problems)
            for reason, count in sorted(planet_files.counts.items()):
                logger.info("planets: %s %d", reason, count)
        counted = census.census(
            registry,
            lambda task, jobs, label: _run(workers, task, jobs, label),
            planet_rows,
        )
        for kind, entry in counted.objects.items():
            logger.info(
                "census: %s %d, %d sources", kind, entry["count"], len(entry["sources"])
            )
        cultures = skycultures.build(
            registry, layout.staging, wikidata, hidden, home, cultures_dir
        )
        index_file, index_entry = system_index.write(listed, names, layout.staging)
        logger.info(
            "system index: %d systems, %d held stars",
            index_entry["systems"],
            index_entry["held"],
        )
        groups = {result.slug: result.files for result in built}
        groups[render.MW.name] = tree.files
        groups[galaxy_tree.TREE.name] = galaxies.files
        for result in [*label_trees, *nebula_trees]:
            groups[result.tree.name] = result.files
        tokens = _publish(layout.pending, layout.staging, groups)
        tokens[shapes.SECTION] = shape_files.entry["token"]
        if cultures is not None:
            tokens[skycultures.TABLE] = cultures.entry["token"]
        if planet_files is not None:
            tokens[planets.SECTION] = planet_files.entry["token"]
        tokens[system_index.SECTION] = index_entry["token"]
        metadata = _metadata(
            registry,
            built,
            family_stars.counts,
            galaxy_kinds.counts,
            tree,
            galaxies,
            label_trees,
            nebula_trees,
            tokens,
            cultures,
            planet_files,
            counted,
            index_entry,
            index_file.size,
            interiors.credits(interior_counts),
            home,
            maps,
            shape_files,
        )
        (layout.staging / METADATA_FILE).write_text(
            json.dumps(metadata, indent=1) + "\n"
        )
        (layout.staging / FAMILIES_FILE).write_text(
            json.dumps(_family_lists(family_stars.brightest), indent=1) + "\n"
        )
        (layout.staging / GALAXY_FAMILIES_FILE).write_text(
            json.dumps(_galaxy_family_lists(galaxy_kinds.brightest), indent=1) + "\n"
        )
        swap.swap(layout.live, layout.staging, layout.old)
    except BaseException:
        for path in (layout.staging, layout.scratch, layout.pending):
            if path.exists():
                shutil.rmtree(path)
        raise
    return Built(
        built,
        tree,
        galaxies,
        label_trees,
        nebula_trees,
        shape_files.files,
        cultures,
        planet_files,
        tokens,
        system_counts,
        family_stars,
        galaxy_kinds,
        index_file,
        index_entry,
    )


def export_extrasolar(
    registry_root: Path = REGISTRY_ROOT,
    out_root: Path = TILES_DIR,
    workers: int = 8,
    cultures_dir: Path | None = None,
) -> dict:
    """Export the registry's tables to `out_root/v1/x/`. Returns the report.

    `cultures_dir` holds the matched sky cultures; None reads the default.
    """
    started = time.monotonic()
    # An undecided galaxy source stops the export before any work.
    galaxy_tree_distribution()
    with _read_registry(registry_root) as registry:
        unreviewed = registry.unreviewed()
        if unreviewed:
            raise ExportRefused(
                f"ingests {unreviewed} have merges that no one has reviewed; check"
                " them, then run space-map-extrasolar review <ingest>"
            )
        layout = Layout(out_root)
        with swap.locked(layout.root):
            result = _export(registry, layout, workers, cultures_dir)
    built, tree, cultures = result.tables, result.tree, result.cultures
    galaxies = result.galaxies
    tile_files = {
        r.slug: [f for f in r.files if not f.path.endswith(tiles.SPLIT_FILE)]
        for r in built
    }
    report = {
        "seconds": round(time.monotonic() - started),
        "tokens": result.tokens,
        "tables": {slug: _sizes(files) for slug, files in tile_files.items()},
        "split_bytes": {
            r.slug: next(f.size for f in r.files if f.path.endswith(tiles.SPLIT_FILE))
            for r in built
        },
        "nodes": _sizes([f for f in tree.files if "/node/" in f.path]),
        "ids": _sizes([f for f in tree.files if "/id/" in f.path]),
        "render": dict(tree.counts),
        "families": {
            slug: [int(n) for n in counts]
            for slug, counts in zip(FAMILIES, result.family_stars.counts.T)
        },
        "galaxy_families": {
            slug: [int(n) for n in counts]
            for slug, counts in zip(
                galaxy_families.FAMILIES, result.galaxy_kinds.counts.T
            )
        },
        "depths": dict(sorted(Counter(node.depth for node in tree.nodes).items())),
        "systems": result.systems,
        "galaxy_tree": {
            "nodes": _sizes([f for f in galaxies.files if "/node/" in f.path]),
            "ids": _sizes([f for f in galaxies.files if "/id/" in f.path]),
            "shapes": _sizes([f for f in galaxies.files if "/shape/" in f.path]),
            "render": dict(galaxies.counts),
            "depths": dict(
                sorted(Counter(node.depth for node in galaxies.nodes).items())
            ),
        },
        "label_trees": {
            r.tree.name: {
                "nodes": _sizes(r.files),
                "rows": dict(r.counts),
                "depths": dict(sorted(Counter(n.depth for n in r.nodes).items())),
            }
            for r in result.label_trees
        },
        "nebula_trees": {
            r.tree.name: {
                "nodes": _sizes([f for f in r.files if "/node/" in f.path]),
                "ids": _sizes([f for f in r.files if "/id/" in f.path]),
                "render": dict(r.counts),
                "depths": dict(sorted(Counter(n.depth for n in r.nodes).items())),
            }
            for r in result.nebula_trees
        },
    }
    culture_files = [] if cultures is None else cultures.files
    report["skycultures"] = _sizes(culture_files)
    report["skycultures_left_out"] = [] if cultures is None else cultures.left_out
    planet_files = [] if result.planet_files is None else result.planet_files.files
    report["planet_systems"] = _sizes(
        [f for f in planet_files if f.path != planets.INDEX_FILE]
    )
    report["planet_index_bytes"] = sum(
        f.size for f in planet_files if f.path == planets.INDEX_FILE
    )
    report["planets"] = (
        {} if result.planet_files is None else dict(result.planet_files.counts)
    )
    report["system_index"] = {
        "systems": result.index_entry["systems"],
        "held": result.index_entry["held"],
        "bytes": result.index_file.size,
    }
    report["files"] = (
        sum(len(r.files) for r in built)
        + len(tree.files)
        + len(galaxies.files)
        + sum(len(r.files) for r in [*result.label_trees, *result.nebula_trees])
        + len(result.shape_files)
        + len(culture_files)
        + len(planet_files)
        # METADATA_FILE, FAMILIES_FILE, GALAXY_FAMILIES_FILE and the system
        # index.
        + 4
    )
    report["bytes"] = (
        sum(f.size for r in built for f in r.files)
        + sum(f.size for f in tree.files)
        + sum(f.size for f in galaxies.files)
        + sum(
            f.size for r in [*result.label_trees, *result.nebula_trees] for f in r.files
        )
        + sum(f.size for f in result.shape_files)
        + sum(f.size for f in culture_files)
        + sum(f.size for f in planet_files)
        + result.index_file.size
    )
    return report


def export_extrasolar_only(
    workers: int,
    registry_root: Path = REGISTRY_ROOT,
    out_root: Path = TILES_DIR,
) -> None:
    """The CLI run. A registry other than the default one writes its matched
    sky cultures to `<root>/skycultures`, as the ingest does, and may not
    write to the served export."""
    default_root = registry_root.resolve() == REGISTRY_ROOT.resolve()
    if not default_root and out_root.resolve() == TILES_DIR.resolve():
        raise ExportRefused(
            f"{registry_root} is not the default registry: name an output root"
            f" other than {TILES_DIR}"
        )
    cultures_dir = None if default_root else registry_root / "skycultures"
    report = export_extrasolar(registry_root, out_root, workers, cultures_dir)
    logger.info("extrasolar export:\n%s", json.dumps(report, indent=1))
