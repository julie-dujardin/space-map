from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[3]
CONFIG_FILE = DATA_DIR / "config.toml"

PROJECT_ROOT = DATA_DIR.parent
# The app's message catalogues, one JSON file per language.
MESSAGES_DIR = PROJECT_ROOT / "frontend" / "messages"

DOWNLOAD_DIR = PROJECT_ROOT.parent / "space-map-downloads"

# Regenerable local state. DOWNLOAD_DIR may sit on a network mount, where
# SQLite's page-level random I/O is both slow and (WAL over NFS) unsafe, so
# the ingest database lives here rather than beside the downloads.
CACHE_DIR = PROJECT_ROOT.parent / "space-map-cache"
DB_DIR = CACHE_DIR / "db"
DB_FILE = DB_DIR / "space-map.db"

# Top-level split inside DOWNLOAD_DIR. Sources are raw external downloads,
# derived/ holds pipeline output (regenerable), archive/ holds bytes kept for
# reference but not on any active code path.
SOURCES_DIR = DOWNLOAD_DIR / "sources"
DERIVED_DIR = DOWNLOAD_DIR / "derived"
ARCHIVE_DIR = DOWNLOAD_DIR / "archive"

SOURCES_POSITION_DIR = SOURCES_DIR / "position"
SOURCES_TEXTURES_DIR = SOURCES_DIR / "textures"
SOURCES_MAPS_DIR = SOURCES_DIR / "maps"
SOURCES_IMAGES_DIR = SOURCES_DIR / "images"
SOURCES_MODELS_DIR = SOURCES_DIR / "models"
# Spacecraft catalogs (NASA-3D-Resources, ESA-SciFleet, manual) vs natural-body
# shape models (mission/radar/lightcurve meshes) — separate pipelines.
SOURCES_MODELS_SPACECRAFT_DIR = SOURCES_MODELS_DIR / "spacecraft"
SOURCES_MODELS_BODIES_DIR = SOURCES_MODELS_DIR / "bodies"
SOURCES_METADATA_DIR = SOURCES_DIR / "metadata"
SOURCES_ATMOSPHERE_DIR = SOURCES_DIR / "atmosphere"
# Star catalogues. Each provider mirrors the upstream path below its own tree.
SOURCES_STARS_DIR = SOURCES_DIR / "stars"
# Published catalogues of the objects outside the solar system that are not
# single stars or planets. One tree for each object class.
SOURCES_CATALOGUES_DIR = SOURCES_DIR / "catalogues"
# Launch-vehicle escape performance: payload-vs-C3 curves, one file per
# vehicle configuration.
SOURCES_LAUNCH_PERFORMANCE_DIR = SOURCES_DIR / "launch-performance"
# Exoplanet catalogues and the star identifiers that join them.
SOURCES_EXOPLANETS_DIR = SOURCES_DIR / "exoplanets"
# Constellation figures and star names of the sky cultures, one tree for each
# dataset.
SOURCES_SKYCULTURES_DIR = SOURCES_DIR / "skycultures"
# 3D and 2D maps of interstellar dust, one tree for each map.
SOURCES_DUST_MAPS_DIR = SOURCES_DIR / "dust-maps"
# Maps and catalogues of ionised gas (H-alpha, H II regions), one tree for each.
SOURCES_EMISSION_DIR = SOURCES_DIR / "emission"

# Hand-authored supplemental overlays the automated providers can't discover
# (mirrors sources/models/spacecraft/manual + Commons manual-extra.json). See
# utils/manual_overlay.py.
SOURCES_MANUAL_DIR = SOURCES_METADATA_DIR / "manual"

DERIVED_POSITION_DIR = DERIVED_DIR / "position"
DERIVED_TEXTURES_DIR = DERIVED_DIR / "textures"
DERIVED_MODELS_DIR = DERIVED_DIR / "models"
# The sky cultures with their stars matched to extrasolar IDs.
DERIVED_SKYCULTURES_DIR = DERIVED_DIR / "skycultures"

# Rover/lander imagery downloads (per-sol frames, official mosaic releases,
# other-world stills) and the sphere textures `space_map_data.panoramas` builds
# from them.
PANORAMA_SOURCES_DIR = SOURCES_IMAGES_DIR / "panoramas"
PANORAMA_DERIVED_DIR = DERIVED_DIR / "panoramas"

EXPORT_DIR = PROJECT_ROOT.parent / "space-map-export"
# Build-only sidecar metadata (incremental sidecars, texture/ring metadata.json)
# is mirrored here so EXPORT_DIR can be served as-is to Cloudflare Pages, which
# caps a deployment at 20k files. Layout under this dir mirrors EXPORT_DIR
# exactly; use sidecar_io.mirror_path to translate between the two.
EXPORT_METADATA_DIR = PROJECT_ROOT.parent / "space-map-export-metadata"

# The surface tile pyramids (v1/tiles/), the mesh tiles of the launch sites
# (v1/structures/) and the extrasolar export (v1/x/, v1/dust/, v1/glow/):
# millions of files, which the export's host caps, so the tile host serves them.
# Like DOWNLOAD_DIR this may sit on a network mount.
TILES_DIR = PROJECT_ROOT.parent / "space-map-tiles"
# Scratch of the extrasolar export into TILES_DIR, tens of GB that it writes
# and reads back: on local disk, as TILES_DIR may sit on a network mount.
EXTRASOLAR_SCRATCH_DIR = CACHE_DIR / "extrasolar-export-scratch"

# Frequently-changing data published on its own, away from the export: a
# re-export is a whole-catalogue rebuild, and this changes every few minutes.
LIVE_DIR = PROJECT_ROOT.parent / "space-map-live"
# Git working tree holding the ground-station archive (see tracking.archive).
ACTIVITY_ARCHIVE_DIR = PROJECT_ROOT.parent / "space-map-activity"

# The extrasolar ID registry and the tables built beside it. It cannot be
# regenerated, so it is not in CACHE_DIR. Only the host that created it mints.
REGISTRY_ROOT = PROJECT_ROOT.parent / "space-map-registry"
# Copies of the registry after each ingest, one directory for each host.
REGISTRY_BACKUP_DIR = DERIVED_DIR / "extrasolar" / "registry"
