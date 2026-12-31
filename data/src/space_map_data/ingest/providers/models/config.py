"""Paths, schema version, and per-tier knobs for the 3D-model provider."""

import re

from space_map_data.utils.paths import (
    DERIVED_MODELS_DIR,
    EXPORT_DIR,
    SOURCES_MODELS_BODIES_DIR,
    SOURCES_MODELS_SPACECRAFT_DIR,
)

MODELS_DOWNLOAD_DIR = SOURCES_MODELS_SPACECRAFT_DIR
NASA_MANIFEST = MODELS_DOWNLOAD_DIR / "nasa-3d-resources.yaml"
NASA_CHECKOUT = MODELS_DOWNLOAD_DIR / "NASA-3D-Resources"
ESA_DIR = MODELS_DOWNLOAD_DIR / "ESA-SciFleet"
# Hand-curated manifest for slugs whose files span multiple catalogs.
# No top-level `source:` block; each file carries its own `source` key.
MERGED_MANIFEST = MODELS_DOWNLOAD_DIR / "merged.yaml"

PROCESSED_DIR = EXPORT_DIR / "v1" / "models"
# Compressed-GLB cache: one pair (high+low knobs) per manifest source file,
# keyed by source sha256 + compression-knobs version. Survives across runs.
CONVERTED_DIR = DERIVED_MODELS_DIR / "converted"

# The spacecraft payload's schema. It also keys the conversion cache, so a bump
# reconverts every source through Blender; bump it only for a change the cached
# GLBs need. A bundle is rewritten whenever its invalidation key changes or its
# GLB carries no payload.
SCHEMA_VERSION = 7
# The same, for natural-body shape models. Split from the spacecraft number
# because the two bundles share nothing but a directory: a spacecraft-only
# field would otherwise reprocess 16k body bundles for nothing.
BODY_SCHEMA_VERSION = 5
# Bump when gltf-transform invocation flags change. Caches with a different
# value reconvert from source.
COMPRESSION_KNOBS_VERSION = "v3-meshopt-webp-doublesided-opaque"

# Catalog metadata propagated into each model's payload and into the
# credits.json aggregate. Keyed by the manifest's top-level ``source.name``
# (NASA) or ``source.catalog`` (ESA) value.
# ``license`` is a Wikimedia-Commons-style short string, exported per model
# (``exports.{tier}.credit.license``) and in the credits.json roll-up. Absent =
# unresolved/flagged, never "unrestricted". An inline manifest ``license`` on a
# one-off entry overrides the catalog default.
MODEL_CATALOGS: dict[str, dict[str, str]] = {
    "NASA-3D-Resources": {
        "url": "https://www.nasa.gov/3d-resources/",
        # Repo doesn't ship a license header; the catalog page covers it.
        "default_attribution": "NASA",
        "license": "Public domain",  # README: "free and without copyright"
    },
    "ESA SciFleet": {
        "url": "https://scifleet.esa.int/",
        "default_attribution": "ESA",
        # A model is imagery + metadata, so ESA's standard multimedia terms apply.
        # https://www.esa.int/ESA_Multimedia/Terms_and_conditions_of_use_of_images_and_videos_available_on_the_esa_website
        "license": "CC BY-SA 3.0 IGO",
    },
    "Space Radar": {
        "url": "https://models.spaceradar.ai/",
        "default_attribution": "Space Radar",
        "license": "MIT",
    },
    # Natural-body shape-model archives. Each body bundle sets its tier
    # ``catalog`` to one of these keys so the credits roll-up lists the archive.
    "PDS Small Bodies Node": {
        "url": "https://pds-smallbodies.astro.umd.edu/",
        "default_attribution": "NASA",
        "license": "Public domain",
    },
    "JAXA/ISAS DARTS": {
        "url": "https://data.darts.isas.jaxa.jp/",
        "default_attribution": "JAXA",
        # ISAS research-data policy is CC BY 4.0-compatible — unlike JAXA's
        # restrictive general image policy (which the JLPEDA Ryugu texture hits).
        "license": "CC BY 4.0",
    },
    "ESA/ESAC Rosetta": {
        "url": "https://www.cosmos.esa.int/web/rosetta",
        "default_attribution": "ESA",
        # Share-alike; a body's PDS-mirrored copy is public domain, so its
        # per-entry license wins for those.
        "license": "CC BY-SA 3.0 IGO",
    },
    "JPL Asteroid Radar Research": {
        "url": "https://echo.jpl.nasa.gov/asteroids/shapes/shapes.html",
        "default_attribution": "NASA",
        "license": "Public domain",
    },
    "NAIF SPICE Archive": {
        "url": "https://naif.jpl.nasa.gov/naif/data.html",
        "default_attribution": "NASA/JPL NAIF",
        "license": "Public domain",
    },
    "DAMIT": {
        "url": "https://damit.cuni.cz/projects/damit/",
        "default_attribution": "DAMIT (Ďurech et al.)",
        "license": "CC BY 4.0",
    },
    "CelestiaContent": {
        "url": "https://github.com/CelestiaProject/CelestiaContent",
        "default_attribution": "CelestiaContent",
        "license": "CC BY 4.0",
    },
}

_NON_COMMERCIAL_ELEMENT = re.compile(r"\bNC\b")


def license_distribution(license: str | None) -> str | None:
    """Where a mesh's licence puts it on the textures' ``distribution`` ladder
    (docs/export-format/textures.md): ``"non-commercial"`` for a Creative
    Commons licence with the NC element, else None for one anyone may serve.

    Read off the licence, so a model entered with its licence is gated with
    no second manifest field to forget.
    """
    if license and _NON_COMMERCIAL_ELEMENT.search(license):
        return "non-commercial"
    return None


# Where an author outside the catalogs publishes, for the credits.json line of
# an author with several models: those have no single source page to link.
# Keyed by the attribution without its note on what was changed.
MODEL_CONTRIBUTOR_PAGES: dict[str, str] = {
    "NASA": "https://science.nasa.gov/3d-resources/",
    "NASA Visualization Technology Applications and Development (VTAD)": "https://science.nasa.gov/3d-resources/",
    "NASA/JPL-Caltech": "https://eyes.nasa.gov/apps/solar-system/",
    "ASParrish / Thingiverse": "https://www.thingiverse.com/ASParrish/designs",
    "Celeste_El / Thingiverse": "https://www.thingiverse.com/Celeste_El/designs",
    "ForestKatsch / Sketchfab": "https://sketchfab.com/ForestKatsch",
    "Smithsonian Institution / Sketchfab": "https://sketchfab.com/Smithsonian",
    "Stanley_Creative / Sketchfab": "https://sketchfab.com/Stanley_Creative",
    "akareactor / Sketchfab": "https://sketchfab.com/akareactor",
    "clarence365 / Sketchfab": "https://sketchfab.com/clarence365",
    "dannzjs / Sketchfab": "https://sketchfab.com/dannzjs",
    "emin31284 / Sketchfab": "https://sketchfab.com/emin31284",
    "rocket0314 / Sketchfab": "https://sketchfab.com/rocket0314",
    "sunnychen753 / Sketchfab": "https://sketchfab.com/sunnychen753",
    "tashtego / Sketchfab": "https://sketchfab.com/tashtego",
    "uperesito / Sketchfab": "https://sketchfab.com/uperesito",
}


# --- Natural-body shape models -------------------------------------------
# Missions + radar tiers convert through Blender like spacecraft; the DAMIT
# lightcurve tier has its own Blender-free path (see bodies/damit.py).
BODY_MANIFEST_TIERS = ("missions", "radar")
# Per-tier cache root; keeps body candidates out of the spacecraft slug space
# on disk while sharing the sha256 + knobs-version scheme.
BODY_CONVERTED_DIR = DERIVED_MODELS_DIR / "converted-bodies"
DAMIT_DIR = SOURCES_MODELS_BODIES_DIR / "lightcurve" / "damit"
# High tier keeps source detail up to this before hitting the file cap; low is
# the distant-LOD budget (~20k tris ≈ 90 KiB meshopt). Bumping either, or the
# gltf-transform flags, invalidates the body cache.
BODY_HIGH_TIER_MAX_TRIS = 400_000
BODY_LOW_TIER_TRIS = 20_000
BODY_KNOBS_VERSION = "v1-body-weld-smooth-decimate-meshopt"
# Blender-free convex-model conversion writes GLBs with this generator tag; the
# resumable DAMIT pass rebuilds when it changes.
DAMIT_KNOBS_VERSION = "v3-gltf-y-up"

# Convertible source formats. `.glb` skips Blender; the rest need it.
# Anything outside this set (`.lwo`, `.7z`, `.7z.001`, …) is silently ignored.
CONVERTIBLE_FORMATS = frozenset({"glb", "fbx", "blend", "obj", "3ds"})

# Cloudflare Pages 25 MiB per-file cap; matches what textures use.
# Slugs whose smallest high-tier conversion exceeds this are skipped with a warning.
MAX_FILE_BYTES = 24 * 1024 * 1024

# Low-tier gltf-transform knobs. Texture-resize is the longest-side cap in pixels;
# simplify ratio is the fraction of triangles to retain.
LOW_TIER_TEXTURE_DIM = 1024
LOW_TIER_SIMPLIFY_RATIO = 0.5
