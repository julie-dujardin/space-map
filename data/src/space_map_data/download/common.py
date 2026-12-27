"""Download orchestration — source registry and main download loop."""

import logging
import tomllib
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx

from space_map_data.download.downloader import (
    Downloader,
    DownloadSkipped,
    tls_context,
)
from space_map_data.download.providers.bjj_rings import BJJRingsDownloader
from space_map_data.download.providers.catalogues.allwise import AllwiseDownloader
from space_map_data.download.providers.catalogues.provider import (
    BlackHoleCataloguesDownloader,
    GalaxyCataloguesDownloader,
    GalaxyStructureCataloguesDownloader,
    NebulaCataloguesDownloader,
    StarClusterCataloguesDownloader,
    StellarModelCataloguesDownloader,
    StellarParameterCataloguesDownloader,
    StellarRemnantCataloguesDownloader,
    TransientCataloguesDownloader,
)
from space_map_data.download.providers.catalogues.simbad import (
    SimbadObjectsDownloader,
)
from space_map_data.download.providers.catalogues.wikidata_simbad import (
    WikidataSimbadIdsDownloader,
)
from space_map_data.download.providers.dust.maps import (
    BayestarDustDownloader,
    DecapsDustDownloader,
    DharmawardenaDustDownloader,
    EdenhoferDustDownloader,
    ExploreDustDownloader,
    GaiaExtinctionMapDownloader,
    PlanckDustDownloader,
)
from space_map_data.download.providers.emission.maps import (
    FinkbeinerHalphaDownloader,
    McCallumHalphaDownloader,
    WiseHiiDownloader,
)
from space_map_data.download.providers.exoplanets.exoplanet_eu import (
    ExoplanetEUDownloader,
)
from space_map_data.download.providers.exoplanets.gaia import ExoplanetGaiaDownloader
from space_map_data.download.providers.exoplanets.name_exo_worlds import (
    NameExoWorldsDownloader,
)
from space_map_data.download.providers.exoplanets.nasa_archive import (
    ExoplanetArchiveDownloader,
)
from space_map_data.download.providers.exoplanets.open_catalogue import (
    OpenExoplanetCatalogueDownloader,
)
from space_map_data.download.providers.exoplanets.simbad import (
    ExoplanetSimbadDownloader,
)
from space_map_data.download.providers.exoplanets.wikidata import (
    WikidataExoplanetsDownloader,
)
from space_map_data.download.providers.gvp import GVPDownloader
from space_map_data.download.providers.iau_nomenclature import IAUNomenclatureDownloader
from space_map_data.download.providers.images.commons import CommonsDownloader
from space_map_data.download.providers.images.earth_cloud_model import (
    EarthCloudModelDownloader,
    EarthCloudModelGfsDownloader,
    EarthCloudModelIconArchiveDownloader,
)
from space_map_data.download.providers.images.earth_clouds import (
    EarthCloudHeightsDownloader,
    EarthCloudsDownloader,
)
from space_map_data.download.providers.images.earth_etopo import EarthEtopoDownloader
from space_map_data.download.providers.images.earth_glo90 import EarthGlo90Downloader
from space_map_data.download.providers.images.earth_lima import EarthLimaDownloader
from space_map_data.download.providers.images.earth_moa import EarthMoaDownloader
from space_map_data.download.providers.images.earth_modis import (
    EarthModisDownloader,
)
from space_map_data.download.providers.images.earth_polar_clouds import (
    EarthPolarCloudsDownloader,
)
from space_map_data.download.providers.images.earth_sea_ice import (
    EarthSeaIceDownloader,
)
from space_map_data.download.providers.images.earth_sentinel2 import (
    EarthSentinel2Downloader,
    EarthSentinel2ObservationsDownloader,
)
from space_map_data.download.providers.images.earth_water import (
    EarthWaterDownloader,
)
from space_map_data.download.providers.images.launch_imagery import (
    LaunchImageryDownloader,
)
from space_map_data.download.providers.images.texture_files import (
    TextureFilesDownloader,
)
from space_map_data.download.providers.ingenuity import IngenuityDownloader
from space_map_data.download.providers.launch_performance import (
    LaunchPerformanceDownloader,
)
from space_map_data.download.providers.manual import ManualDownloader
from space_map_data.download.providers.metadata.texture_sources import (
    TextureSourcesDownloader,
)
from space_map_data.download.providers.objects.astersat import AsterSatDownloader
from space_map_data.download.providers.objects.celestrak import CelesTrakDownloader
from space_map_data.download.providers.objects.gcat import GCATDownloader
from space_map_data.download.providers.objects.gcat_deep import GCATDeepDownloader
from space_map_data.download.providers.objects.johnston import JohnstonDownloader
from space_map_data.download.providers.objects.jpl_satellite_discovery import (
    JPLSatelliteDiscoveryDownloader,
)
from space_map_data.download.providers.objects.jpl_satellite_physical import (
    JPLSatellitePhysicalDownloader,
)
from space_map_data.download.providers.objects.mpc_discoveries import (
    MPCDiscoveriesDownloader,
)
from space_map_data.download.providers.objects.sbdb import SBDBDownloader
from space_map_data.download.providers.objects.sbdb_moons import (
    SBDBMoonsDownloader,
)
from space_map_data.download.providers.objects.spacetrack import SpaceTrackDownloader
from space_map_data.download.providers.objects.ssodnet import SsODNetDownloader
from space_map_data.download.providers.psg import PSGAtmosphereDownloader
from space_map_data.download.providers.skycultures.bucur import (
    BucurConstellationsDownloader,
)
from space_map_data.download.providers.skycultures.simbad import (
    SkycultureSimbadDownloader,
)
from space_map_data.download.providers.skycultures.stellarium import (
    StellariumSkyculturesDownloader,
)
from space_map_data.download.providers.spice import (
    DeepcatSynthDownloader,
    HorizonsSyntheticDownloader,
    ProbesDownloader,
    PropagationDownloader,
    SmallBodyChebyshevDownloader,
    SpacetrackTleDownloader,
    SpiceDownloader,
)
from space_map_data.download.providers.stars.atnf_simbad import AtnfSimbadDownloader
from space_map_data.download.providers.stars.cds import CDSStarCataloguesDownloader
from space_map_data.download.providers.stars.desi_white_dwarf_gaia import (
    DesiWhiteDwarfGaiaDownloader,
)
from space_map_data.download.providers.stars.el_badry import (
    ElBadryBinariesDownloader,
)
from space_map_data.download.providers.stars.gaia_ap import (
    GaiaApEmissionDownloader,
    GaiaApHotDownloader,
    GaiaApRvsDownloader,
    GaiaApXpDownloader,
)
from space_map_data.download.providers.stars.gaia_cross_match import (
    GaiaCrossMatchDownloader,
)
from space_map_data.download.providers.stars.gaia_dr3_neighbourhood import (
    GaiaDr3NeighbourhoodDownloader,
)
from space_map_data.download.providers.stars.gaia_dr3_source import (
    GaiaDr3SourceDownloader,
)
from space_map_data.download.providers.stars.gaia_magellanic import (
    GaiaLmcSmcCrowdedFieldDownloader,
    GaiaLmcSmcMembersDownloader,
    GaiaLmcSmcRrlyraeDownloader,
    GaiaLmcSmcSourceDownloader,
)
from space_map_data.download.providers.stars.gaia_named import (
    GaiaNamedStarsDownloader,
)
from space_map_data.download.providers.stars.gaia_nss import (
    GaiaNssAccelerationAstroDownloader,
    GaiaNssMassesDownloader,
    GaiaNssMultiplicityDownloader,
    GaiaNssResolvedPairDownloader,
    GaiaNssTwoBodyOrbitDownloader,
)
from space_map_data.download.providers.stars.gaia_source import GaiaSourceDownloader
from space_map_data.download.providers.stars.gcvs_simbad import GcvsSimbadDownloader
from space_map_data.download.providers.stars.iau_names import IAUStarNamesDownloader
from space_map_data.download.providers.stars.msc import MSCDownloader
from space_map_data.download.providers.stars.obrien_white_dwarfs import (
    ObrienWhiteDwarfsDownloader,
)
from space_map_data.download.providers.stars.orb6 import ORB6Downloader
from space_map_data.download.providers.stars.pastel_simbad import (
    PastelSimbadDownloader,
)
from space_map_data.download.providers.stars.sbx import SBXDownloader
from space_map_data.download.providers.stars.simbad_stars import (
    SimbadStarsDownloader,
)
from space_map_data.download.providers.stars.spicy_gaia import SpicyGaiaDownloader
from space_map_data.download.providers.stars.ultracoolsheet import (
    UltracoolSheetDownloader,
)
from space_map_data.download.providers.stars.wds import WDSDownloader
from space_map_data.download.providers.stars.wikidata_stars import (
    WikidataStarsDownloader,
)
from space_map_data.download.providers.three_d.body_shapes import BodyShapesDownloader
from space_map_data.download.providers.three_d.damit import DAMITDownloader
from space_map_data.download.providers.three_d.esa import ESA3DDownloader
from space_map_data.download.providers.three_d.nasa import NASA3DResourcesDownloader
from space_map_data.download.providers.wikidata import WikidataDownloader
from space_map_data.download.providers.wikipedia import WikipediaDownloader
from space_map_data.utils.paths import CONFIG_FILE, DOWNLOAD_DIR

logger = logging.getLogger(__name__)


PROVIDERS_CLASSES = [
    CelesTrakDownloader,
    SpaceTrackDownloader,
    GCATDownloader,
    GCATDeepDownloader,
    SBDBDownloader,
    SBDBMoonsDownloader,
    AsterSatDownloader,
    JohnstonDownloader,
    SsODNetDownloader,
    MPCDiscoveriesDownloader,
    JPLSatelliteDiscoveryDownloader,
    JPLSatellitePhysicalDownloader,
    # Ordered: SIMBAD reads the three catalogues, and Gaia reads SIMBAD.
    ExoplanetArchiveDownloader,
    ExoplanetEUDownloader,
    OpenExoplanetCatalogueDownloader,
    ExoplanetSimbadDownloader,
    ExoplanetGaiaDownloader,
    NameExoWorldsDownloader,
    SpiceDownloader,
    ProbesDownloader,
    HorizonsSyntheticDownloader,
    PropagationDownloader,
    SmallBodyChebyshevDownloader,
    DeepcatSynthDownloader,
    SpacetrackTleDownloader,
    # Ordered: Wikidata fetches the entities of the star and planet items.
    WikidataStarsDownloader,
    WikidataExoplanetsDownloader,
    WikidataDownloader,
    ManualDownloader,
    WikipediaDownloader,
    CommonsDownloader,
    EarthPolarCloudsDownloader,
    EarthCloudsDownloader,
    EarthCloudHeightsDownloader,
    EarthCloudModelDownloader,
    EarthCloudModelIconArchiveDownloader,
    EarthCloudModelGfsDownloader,
    EarthWaterDownloader,
    EarthSentinel2Downloader,
    EarthSentinel2ObservationsDownloader,
    EarthEtopoDownloader,
    EarthGlo90Downloader,
    EarthLimaDownloader,
    EarthMoaDownloader,
    EarthModisDownloader,
    EarthSeaIceDownloader,
    # After GCAT, which places the pads.
    LaunchImageryDownloader,
    IAUNomenclatureDownloader,
    TextureSourcesDownloader,
    TextureFilesDownloader,
    BJJRingsDownloader,
    LaunchPerformanceDownloader,
    PSGAtmosphereDownloader,
    GVPDownloader,
    IngenuityDownloader,
    NASA3DResourcesDownloader,
    ESA3DDownloader,
    BodyShapesDownloader,
    DAMITDownloader,
    # Ordered: gaia_source reads the neighbourhood files, and the parameter
    # and NSS tables keep the stars gaia_source wrote.
    GaiaDr3SourceDownloader,
    GaiaDr3NeighbourhoodDownloader,
    GaiaSourceDownloader,
    GaiaApXpDownloader,
    GaiaApRvsDownloader,
    GaiaApHotDownloader,
    GaiaApEmissionDownloader,
    GaiaNssTwoBodyOrbitDownloader,
    GaiaNssAccelerationAstroDownloader,
    GaiaNssMassesDownloader,
    GaiaNssResolvedPairDownloader,
    GaiaNssMultiplicityDownloader,
    GaiaCrossMatchDownloader,
    # Ordered: the source and crowded-field rows read the regions of the members.
    GaiaLmcSmcMembersDownloader,
    GaiaLmcSmcSourceDownloader,
    GaiaLmcSmcRrlyraeDownloader,
    GaiaLmcSmcCrowdedFieldDownloader,
    CDSStarCataloguesDownloader,
    StellarParameterCataloguesDownloader,
    StellarModelCataloguesDownloader,
    PastelSimbadDownloader,
    GcvsSimbadDownloader,
    SpicyGaiaDownloader,
    # Ordered: SIMBAD resolves the IAU names, the Gaia rows of the named
    # stars come from the SIMBAD list, and their distances from those rows.
    IAUStarNamesDownloader,
    SimbadStarsDownloader,
    GaiaNamedStarsDownloader,
    UltracoolSheetDownloader,
    WDSDownloader,
    MSCDownloader,
    ORB6Downloader,
    SBXDownloader,
    ObrienWhiteDwarfsDownloader,
    ElBadryBinariesDownloader,
    # Ordered: AllWISE chooses its galaxies from the galaxy catalogues.
    GalaxyCataloguesDownloader,
    AllwiseDownloader,
    GalaxyStructureCataloguesDownloader,
    StarClusterCataloguesDownloader,
    NebulaCataloguesDownloader,
    # Ordered: the SIMBAD query of the ATNF pulsars and the Gaia query of the
    # DESI white dwarfs read the stellar remnant catalogues.
    StellarRemnantCataloguesDownloader,
    AtnfSimbadDownloader,
    DesiWhiteDwarfGaiaDownloader,
    BlackHoleCataloguesDownloader,
    TransientCataloguesDownloader,
    SimbadObjectsDownloader,
    WikidataSimbadIdsDownloader,
    StellariumSkyculturesDownloader,
    # Ordered: the SIMBAD names come from Bucur's files.
    BucurConstellationsDownloader,
    SkycultureSimbadDownloader,
    EdenhoferDustDownloader,
    BayestarDustDownloader,
    DecapsDustDownloader,
    PlanckDustDownloader,
    GaiaExtinctionMapDownloader,
    ExploreDustDownloader,
    DharmawardenaDustDownloader,
    McCallumHalphaDownloader,
    FinkbeinerHalphaDownloader,
    WiseHiiDownloader,
]
SOURCES: dict[str, type[Downloader]] = {cls.name: cls for cls in PROVIDERS_CLASSES}

# Large or one-shot sources stay out of routine downloads.
EXPLICIT_ONLY: frozenset[str] = frozenset(
    cls.name
    for cls in (
        EarthCloudHeightsDownloader,
        EarthCloudModelDownloader,
        EarthCloudModelGfsDownloader,
        EarthCloudModelIconArchiveDownloader,
        EarthSentinel2Downloader,
        EarthSentinel2ObservationsDownloader,
        EarthEtopoDownloader,
        EarthGlo90Downloader,
        EarthLimaDownloader,
        EarthMoaDownloader,
        EarthModisDownloader,
        EarthSeaIceDownloader,
        LaunchImageryDownloader,
        GaiaSourceDownloader,
        GaiaDr3NeighbourhoodDownloader,
        GaiaApXpDownloader,
        GaiaApRvsDownloader,
        GaiaApHotDownloader,
        GaiaApEmissionDownloader,
        GaiaNssTwoBodyOrbitDownloader,
        GaiaNssAccelerationAstroDownloader,
        GaiaNssMassesDownloader,
        GaiaNssResolvedPairDownloader,
        GaiaNssMultiplicityDownloader,
        GaiaLmcSmcMembersDownloader,
        GaiaLmcSmcSourceDownloader,
        GaiaLmcSmcRrlyraeDownloader,
        GaiaLmcSmcCrowdedFieldDownloader,
    )
)
# The sources of a run that names none.
ALL_SOURCES = [name for name in SOURCES if name not in EXPLICIT_ONLY]


@dataclass
class ProviderResult:
    name: str
    ok: bool
    # The failure, or why a skipped provider has work left.
    error: str | None = None
    skipped: bool = False


def load_config() -> dict[str, Any]:
    """Load download configuration from config.toml."""
    if not CONFIG_FILE.exists():
        raise FileNotFoundError(f"Config file not found at {CONFIG_FILE}")
    with CONFIG_FILE.open("rb") as f:
        return tomllib.load(f)


def download(
    sources: list[str] | None = None,
    limit: int | None = 50_000,
    *,
    force: bool = False,
    epoch: date | None = None,
) -> list[ProviderResult]:
    """Download data from the given sources (default: all).

    Each provider is tried independently; a failure is logged and recorded
    but does not stop the loop.
    """
    DOWNLOAD_DIR.mkdir(exist_ok=True)
    # In PROVIDERS_CLASSES order, so a provider runs after the ones it reads.
    order = list(SOURCES)
    selected = (
        list(ALL_SOURCES) if sources is None else sorted(sources, key=order.index)
    )

    config = load_config()
    user_agent = config["download"]["user_agent"]

    results: list[ProviderResult] = []
    with httpx.Client(
        headers={"User-Agent": user_agent},
        follow_redirects=True,
        timeout=60.0,
        verify=tls_context(),
    ) as client:
        for name in selected:
            cls = SOURCES[name]
            try:
                downloader = cls(client)
                if not force and downloader.is_complete(limit):
                    logger.info("Skipping %s (already complete)", name)
                    results.append(ProviderResult(name, ok=True, skipped=True))
                    continue
                downloader.download(limit=limit, epoch=epoch, force=force)
                results.append(ProviderResult(name, ok=True))
            except DownloadSkipped as e:
                logger.info("Skipping %s: %s", name, e)
                results.append(
                    ProviderResult(name, ok=True, skipped=True, error=str(e))
                )
            except Exception as e:
                logger.exception("Provider %s failed", name)
                results.append(
                    ProviderResult(name, ok=False, error=f"{type(e).__name__}: {e}")
                )
    return results
