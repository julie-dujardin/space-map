"""Freshness report for `v1/status.json`, backing the `/status` page.

One row per download provider, read from the `metadata.json` each writes into
its own output tree. Labels here are proper nouns and ship as-is; the frontend
keys localized category names off `category`.

A row is due once the scheduler should have refreshed it and has not: the
provider's own freshness window plus the wait for the scheduler's next pass.
The page and the scheduler then agree, instead of the page flagging a source
in the hours between its window lapsing and the pass that refreshes it.
"""

import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import orjson

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.common import SOURCES
from space_map_data.scheduler.jobs import revisit_period
from space_map_data.utils.paths import EXPORT_DIR

logger = logging.getLogger(__name__)


# Render order on the page; ids carry localized labels in the frontend.
CATEGORIES: tuple[str, ...] = (
    "orbits",
    "ephemerides",
    "reference",
    "imagery",
    "models",
    "science",
)


@dataclass(frozen=True)
class SourceInfo:
    """Display metadata for one provider — what the row says before dates."""

    label: str
    homepage: str
    category: str
    # Built here from data already on disk rather than fetched, so an old date
    # means the pipeline step has not re-run, not that an upstream went quiet.
    derived: bool = False


# No freshness to report. These are one-shot pulls that never expire, and
# catalogues that no export reads yet.
UNLISTED: frozenset[str] = frozenset(
    {
        PROVIDERS.BJJ_RINGS,
        PROVIDERS.EARTH_CLOUD_HEIGHTS,
        PROVIDERS.EARTH_CLOUD_MODEL,
        PROVIDERS.EARTH_CLOUD_MODEL_GFS,
        PROVIDERS.EARTH_CLOUD_MODEL_ICON_ARCHIVE,
        PROVIDERS.EARTH_ETOPO,
        PROVIDERS.EARTH_GLO90,
        PROVIDERS.EARTH_LIMA,
        PROVIDERS.EARTH_MOA,
        PROVIDERS.EARTH_MODIS,
        PROVIDERS.EARTH_SEA_ICE,
        PROVIDERS.EARTH_SENTINEL2_OBSERVATIONS,
        PROVIDERS.INGENUITY,
        PROVIDERS.LAUNCH_IMAGERY,
        PROVIDERS.TEXTURE_FILES,
        PROVIDERS.GAIA_SOURCE,
        PROVIDERS.GAIA_DR3_SOURCE,
        PROVIDERS.GAIA_DR3_NEIGHBOURHOOD,
        PROVIDERS.GAIA_AP_XP,
        PROVIDERS.GAIA_AP_RVS,
        PROVIDERS.GAIA_AP_HOT,
        PROVIDERS.GAIA_AP_EMISSION,
        PROVIDERS.GAIA_NSS_TWO_BODY_ORBIT,
        PROVIDERS.GAIA_NSS_ACCELERATION_ASTRO,
        PROVIDERS.GAIA_NSS_MASSES,
        PROVIDERS.GAIA_NSS_RESOLVED_PAIR,
        PROVIDERS.GAIA_NSS_MULTIPLICITY,
        PROVIDERS.GAIA_CROSS_MATCH,
        PROVIDERS.GAIA_LMC_SMC_MEMBERS,
        PROVIDERS.GAIA_LMC_SMC_SOURCE,
        PROVIDERS.GAIA_LMC_SMC_RRLYRAE,
        PROVIDERS.GAIA_LMC_SMC_CROWDED_FIELD,
        PROVIDERS.CDS_STAR_CATALOGUES,
        PROVIDERS.SIMBAD_STARS,
        PROVIDERS.GAIA_NAMED_STARS,
        PROVIDERS.ULTRACOOLSHEET,
        PROVIDERS.WDS,
        PROVIDERS.MSC,
        PROVIDERS.EL_BADRY_BINARIES,
        PROVIDERS.ORB6,
        PROVIDERS.SBX,
        PROVIDERS.OBRIEN_WHITE_DWARFS,
        PROVIDERS.GALAXY_CATALOGUES,
        PROVIDERS.ALLWISE,
        PROVIDERS.GALAXY_STRUCTURE_CATALOGUES,
        PROVIDERS.STAR_CLUSTER_CATALOGUES,
        PROVIDERS.NEBULA_CATALOGUES,
        PROVIDERS.STELLAR_REMNANT_CATALOGUES,
        PROVIDERS.BLACK_HOLE_CATALOGUES,
        PROVIDERS.TRANSIENT_CATALOGUES,
        PROVIDERS.STELLAR_PARAMETER_CATALOGUES,
        PROVIDERS.STELLAR_MODEL_CATALOGUES,
        PROVIDERS.PASTEL_SIMBAD,
        PROVIDERS.GCVS_SIMBAD,
        PROVIDERS.SPICY_GAIA,
        PROVIDERS.DESI_WHITE_DWARF_GAIA,
        PROVIDERS.ATNF_SIMBAD,
        PROVIDERS.SIMBAD_OBJECTS,
        PROVIDERS.WIKIDATA_SIMBAD_IDS,
        PROVIDERS.STELLARIUM_SKYCULTURES,
        PROVIDERS.BUCUR_CONSTELLATIONS,
        PROVIDERS.SKYCULTURE_SIMBAD,
        PROVIDERS.EDENHOFER_DUST,
        PROVIDERS.BAYESTAR_DUST,
        PROVIDERS.DECAPS_DUST,
        PROVIDERS.PLANCK_DUST,
        PROVIDERS.GAIA_EXTINCTION_MAP,
        PROVIDERS.EXPLORE_DUST,
        PROVIDERS.DHARMAWARDENA_DUST,
        PROVIDERS.MCCALLUM_HALPHA,
        PROVIDERS.FINKBEINER_HALPHA,
        PROVIDERS.WISE_HII,
    }
)

SOURCE_CATALOG: dict[str, SourceInfo] = {
    PROVIDERS.CELESTRAK: SourceInfo("CelesTrak", "https://celestrak.org/", "orbits"),
    PROVIDERS.SPACETRACK: SourceInfo(
        "Space-Track.org", "https://www.space-track.org/", "orbits"
    ),
    PROVIDERS.GCAT: SourceInfo(
        "GCAT — General Catalog of Artificial Space Objects",
        "https://planet4589.org/space/gcat/",
        "orbits",
    ),
    PROVIDERS.GCAT_DEEP: SourceInfo(
        "DeepCat — Deep Space Catalog",
        "https://planet4589.org/space/deepcat/",
        "orbits",
    ),
    PROVIDERS.SBDB: SourceInfo(
        "JPL Small-Body Database",
        "https://ssd.jpl.nasa.gov/tools/sbdb_query.html",
        "orbits",
    ),
    PROVIDERS.SBDB_MOONS: SourceInfo(
        "JPL SBDB — planetary satellites",
        "https://ssd.jpl.nasa.gov/tools/sbdb_lookup.html",
        "orbits",
    ),
    PROVIDERS.ASTERSAT: SourceInfo(
        "Natural Satellites Data Base (SAI / IMCCE)",
        "https://www.sai.msu.ru/neb/nss/",
        "orbits",
    ),
    PROVIDERS.JOHNSTON: SourceInfo(
        "Johnston's Archive — asteroids with satellites",
        "https://www.johnstonsarchive.net/astro/asteroidmoons.html",
        "orbits",
    ),
    PROVIDERS.SSODNET: SourceInfo(
        "SsODNet (IMCCE)", "https://ssp.imcce.fr/webservices/ssodnet/", "orbits"
    ),
    PROVIDERS.MPC_DISCOVERIES: SourceInfo(
        "Minor Planet Center — discovery circumstances",
        "https://www.minorplanetcenter.net/iau/lists/NumberedMPs.html",
        "orbits",
    ),
    PROVIDERS.JPL_SATELLITE_DISCOVERY: SourceInfo(
        "JPL planetary satellite discovery circumstances",
        "https://ssd.jpl.nasa.gov/sats/discovery.html",
        "orbits",
    ),
    PROVIDERS.JPL_SATELLITE_PHYSICAL: SourceInfo(
        "JPL planetary satellite physical parameters",
        "https://ssd.jpl.nasa.gov/sats/phys_par/",
        "orbits",
    ),
    PROVIDERS.EXOPLANET_ARCHIVE: SourceInfo(
        "NASA Exoplanet Archive",
        "https://exoplanetarchive.ipac.caltech.edu/",
        "orbits",
    ),
    PROVIDERS.EXOPLANET_EU: SourceInfo(
        "Extrasolar Planets Encyclopaedia", "https://exoplanet.eu/", "orbits"
    ),
    PROVIDERS.OPEN_EXOPLANET_CATALOGUE: SourceInfo(
        "Open Exoplanet Catalogue",
        "https://github.com/OpenExoplanetCatalogue/open_exoplanet_catalogue",
        "orbits",
    ),
    PROVIDERS.EXOPLANET_SIMBAD: SourceInfo(
        "SIMBAD (CDS) — exoplanet and host identifiers",
        "https://simbad.cds.unistra.fr/simbad/",
        "orbits",
    ),
    PROVIDERS.EXOPLANET_GAIA: SourceInfo(
        "Gaia DR4 (ESA) — exoplanet tables",
        "https://gea.esac.esa.int/archive/",
        "orbits",
    ),
    PROVIDERS.NAME_EXO_WORLDS: SourceInfo(
        "IAU NameExoWorlds", "https://nameexoworlds.iau.org/", "reference"
    ),
    PROVIDERS.SPICE: SourceInfo(
        "NAIF generic kernels",
        "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/",
        "ephemerides",
    ),
    PROVIDERS.SPICE_PROBES: SourceInfo(
        "Mission SPK archives (NAIF, ESA, PDS, JAXA)",
        "https://naif.jpl.nasa.gov/naif/data_archived.html",
        "ephemerides",
    ),
    PROVIDERS.SPICE_HORIZONS_SYNTH: SourceInfo(
        "JPL Horizons", "https://ssd.jpl.nasa.gov/horizons/", "ephemerides"
    ),
    PROVIDERS.SPICE_PROBES_PROPAGATION: SourceInfo(
        "Propagated spacecraft trajectories",
        "https://naif.jpl.nasa.gov/naif/data_archived.html",
        "ephemerides",
        derived=True,
    ),
    PROVIDERS.SPICE_SMALL_BODY_CHEBYSHEV: SourceInfo(
        "Small-body Chebyshev fits",
        "https://ssd.jpl.nasa.gov/tools/sbdb_query.html",
        "ephemerides",
        derived=True,
    ),
    PROVIDERS.SPICE_DEEPCAT: SourceInfo(
        "DeepCat trajectories",
        "https://planet4589.org/space/deepcat/",
        "ephemerides",
        derived=True,
    ),
    PROVIDERS.SPICE_SPACETRACK_TLE: SourceInfo(
        "Escape trajectories from Space-Track elements",
        "https://www.space-track.org/",
        "ephemerides",
        derived=True,
    ),
    PROVIDERS.WIKIDATA: SourceInfo(
        "Wikidata", "https://www.wikidata.org/", "reference"
    ),
    PROVIDERS.WIKIPEDIA: SourceInfo(
        "Wikipedia", "https://www.wikipedia.org/", "reference"
    ),
    PROVIDERS.COMMONS: SourceInfo(
        "Wikimedia Commons", "https://commons.wikimedia.org/", "reference"
    ),
    PROVIDERS.MANUAL: SourceInfo(
        "Wikidata — hand-curated objects", "https://www.wikidata.org/", "reference"
    ),
    PROVIDERS.IAU_NOMENCLATURE: SourceInfo(
        "IAU Gazetteer of Planetary Nomenclature (USGS)",
        "https://planetarynames.wr.usgs.gov/",
        "reference",
    ),
    PROVIDERS.WIKIDATA_STARS: SourceInfo(
        "Wikidata — star items", "https://www.wikidata.org/", "reference"
    ),
    PROVIDERS.WIKIDATA_EXOPLANETS: SourceInfo(
        "Wikidata — exoplanet items", "https://www.wikidata.org/", "reference"
    ),
    PROVIDERS.IAU_STAR_NAMES: SourceInfo(
        "IAU Catalog of Star Names",
        "https://exopla.net/star-names/modern-iau-star-names/",
        "reference",
    ),
    PROVIDERS.TEXTURE_SOURCES: SourceInfo(
        "Texture provenance pages (NASA, USGS, ESA)",
        "https://photojournal.jpl.nasa.gov/",
        "imagery",
    ),
    PROVIDERS.EARTH_POLAR_CLOUDS: SourceInfo(
        "Polar cloud passes (NOAA VIIRS)",
        "https://registry.opendata.aws/noaa-jpss/",
        "imagery",
    ),
    PROVIDERS.EARTH_CLOUDS: SourceInfo(
        "Geostationary infrared mosaic (EUMETSAT)",
        "https://view.eumetsat.int/",
        "imagery",
    ),
    PROVIDERS.EARTH_WATER: SourceInfo(
        "OpenStreetMap water polygons, GSHHG shorelines and Copernicus Water Bodies",
        "https://osmdata.openstreetmap.de/data/water-polygons.html",
        "imagery",
    ),
    PROVIDERS.EARTH_SENTINEL2: SourceInfo(
        "Sentinel-2 quarterly cloudless mosaics (Copernicus Data Space)",
        "https://stac.dataspace.copernicus.eu/v1/collections/sentinel-2-global-mosaics",
        "imagery",
    ),
    PROVIDERS.NASA_3D: SourceInfo(
        "NASA 3D Resources",
        "https://github.com/nasa/NASA-3D-Resources",
        "models",
    ),
    PROVIDERS.ESA_3D: SourceInfo(
        "ESA Science Satellite Fleet", "https://scifleet.esa.int/", "models"
    ),
    PROVIDERS.BODY_SHAPES: SourceInfo(
        "Shape models (PDS SBN, DARTS, ESAC)",
        "https://sbn.psi.edu/pds/shape-models/",
        "models",
    ),
    PROVIDERS.DAMIT: SourceInfo(
        "DAMIT — asteroid lightcurve inversion models",
        "https://astro.troja.mff.cuni.cz/projects/damit/",
        "models",
    ),
    PROVIDERS.PSG_ATMOSPHERE: SourceInfo(
        "NASA GSFC Planetary Spectrum Generator",
        "https://psg.gsfc.nasa.gov/",
        "science",
    ),
    PROVIDERS.GVP: SourceInfo(
        "Smithsonian Global Volcanism Program",
        "https://volcano.si.edu/",
        "science",
    ),
    PROVIDERS.LAUNCH_PERFORMANCE: SourceInfo(
        "Launch-vehicle escape performance (Zubrin et al.)",
        "https://doi.org/10.48550/arXiv.2310.05994",
        "science",
    ),
}


def _read_metadata(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        meta = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Couldn't read %s: %s", path, exc)
        return None
    return meta if isinstance(meta, dict) else None


def source_entry(
    name: str,
    info: SourceInfo,
    meta: dict | None,
    due_after: timedelta | None,
) -> dict:
    """One `sources` row.

    A provider with no metadata yet keeps its row minus the dates rather than
    being dropped — the page has to be able to say a source has never run.
    """
    entry: dict = {
        "id": name,
        "label": info.label,
        "homepage": info.homepage,
        "category": info.category,
    }
    if info.derived:
        entry["derived"] = True
    if due_after is not None:
        days = due_after.total_seconds() / 86400
        entry["due_after_days"] = int(days) if days.is_integer() else round(days, 1)
    if meta is None:
        return entry

    downloaded_at = meta.get("downloaded_at")
    if isinstance(downloaded_at, str):
        entry["downloaded_at"] = downloaded_at
    # Only SBDB distinguishes the two: `downloaded_at` moves when the mirror
    # content changed, `checked_at` on every completed sync.
    checked_at = meta.get("checked_at")
    if isinstance(checked_at, str) and checked_at != downloaded_at:
        entry["checked_at"] = checked_at
    record_count = meta.get("record_count")
    if isinstance(record_count, int):
        entry["record_count"] = record_count
    return entry


def ordered_catalog() -> list[tuple[str, SourceInfo]]:
    """The catalog in page order: by category, then as listed within one."""
    return sorted(
        SOURCE_CATALOG.items(), key=lambda kv: CATEGORIES.index(kv[1].category)
    )


def build_status() -> dict:
    """Collect every provider's last-download record."""
    sources: list[dict] = []
    with httpx.Client() as client:
        for name, info in ordered_catalog():
            downloader = SOURCES[name](client)
            meta = _read_metadata(downloader.metadata_file)
            if meta is None:
                logger.info("%s: no download recorded yet", name)
            due_after = None
            if downloader.max_age is not None:
                due_after = downloader.max_age + revisit_period(name)
            sources.append(source_entry(name, info, meta, due_after))

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "categories": list(CATEGORIES),
        "sources": sources,
    }


def write_status(out_dir: Path) -> None:
    """Emit `v1/status.json` — one freshness row per download provider."""
    t0 = time.monotonic()
    payload = build_status()
    (out_dir / "status.json").write_bytes(
        orjson.dumps(payload, option=orjson.OPT_INDENT_2)
    )
    dated = sum(1 for s in payload["sources"] if "downloaded_at" in s)
    logger.info(
        "Wrote status.json (%d sources, %d dated) in %.1fs",
        len(payload["sources"]),
        dated,
        time.monotonic() - t0,
    )


def export_status_only() -> None:
    """`space-map-export --only status` — additive, no DB needed."""
    out_dir = EXPORT_DIR / "v1"
    out_dir.mkdir(parents=True, exist_ok=True)
    write_status(out_dir)
