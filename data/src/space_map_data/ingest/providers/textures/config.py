"""Shared constants and paths for the textures provider."""

from space_map_data.utils.paths import (
    CACHE_DIR,
    DERIVED_TEXTURES_DIR,
    EXPORT_DIR,
    SOURCES_TEXTURES_DIR,
    TILES_DIR,
)

# Per-body surface textures (flat — filename encodes the body). The root
# manifest in constants/manifests/textures/ maps them.
RAW_DIR = SOURCES_TEXTURES_DIR / "surfaces"
PROCESSED_DIR = EXPORT_DIR / "v1" / "textures"
# Per-texture scraped source metadata (written by the texture_sources downloader);
# used as a fallback for `attribution` when the manifest doesn't provide one.
SOURCE_METADATA_PARSED_DIR = DERIVED_TEXTURES_DIR / "source-metadata" / "parsed"
# Per-body cloud source directories. Earth's is date-partitioned (3h cadence
# from the earth_clouds downloader); other bodies are single static images
# next to a `metadata.json` describing the source.
CLOUDS_DIR = SOURCES_TEXTURES_DIR / "clouds"
EARTH_CLOUDS_DIR = CLOUDS_DIR / "earth"
# Polar caps of Earth's cloud masks, as `<north|south>/YYYYMMDDHH.png`.
EARTH_CLOUD_CAPS_DIR = SOURCES_TEXTURES_DIR / "clouds-caps"
# Widest tier of a cloud snapshot. Tiles hold the rest of its detail.
CLOUDS_TIER_WIDTH = 8192
# Upstream publishes on a 3 h UTC grid. Consecutive slots are one step apart;
# a larger step is a real hole in coverage, which the export reports so the
# renderer doesn't hold one picture across it.
CLOUDS_SLOT_HOURS = 3

# Maps cloud subdirectory name → body id, NAIF or an exoplanet page id. Each
# entry's processed bundle lands at `PROCESSED_DIR / f"{body_id}_clouds"`.
# Titan is deliberately absent: its haze is drawn by the atmosphere shell, so
# an opaque overlay on top of it doubles the same layer.
CLOUD_SOURCES: dict[str, str] = {
    "earth": "naif-399",
    "venus": "naif-299",
    "55-cnc-e": "x-18059543-b-4",
}

# User-facing organisation + description for static cloud bundles. The
# downloaded sidecar's `description` is a rendering hint, not credit copy,
# so we override it here. Keyed by body id.
CLOUDS_STATIC_META: dict[str, tuple[str, str]] = {
    "naif-299": (
        "Björn Jónsson",
        "Ultraviolet cloud map mosaicked from Galileo SSI flyby imagery.",
    ),
    "x-18059543-b-4": ("NASA", "Cloud layer of an artist's impression."),
}


# Suffix appended to a body id to name its processed cloud bundle directory.
CLOUDS_SUFFIX = "_clouds"
# Parallel to the Earth surface texture; the renderer layers it on top of naif-399.
EARTH_CLOUDS_OBJECT_ID = f"{CLOUD_SOURCES['earth']}{CLOUDS_SUFFIX}"
# Earth's clouds with the height of their tops: the tiers, model pictures and
# tiles of the stacked layout (see `cloud_tiles`). The `_clouds` bundle keeps
# the older layout for deployed readers, and its metadata describes both.
EARTH_CLOUD_STACK_ID = f"{CLOUD_SOURCES['earth']}_cloudstack"


def clouds_object_id(body_id: str) -> str:
    """Bundle directory name for a body's cloud overlay (sibling of its surface texture)."""
    return f"{body_id}{CLOUDS_SUFFIX}"


# Suffix on the export directory holding a body's specular/roughness bundle —
# sibling of the surface texture, mirrors the `_clouds` convention.
SPECULAR_SUFFIX = "_specular"
# Sibling bundle for an emissive night-lights map (e.g. NASA Black Marble for
# Earth). Same shape as `_specular`: single-frame, served from
# `{body}{NIGHT_SUFFIX}/{tier}.webp`.
NIGHT_SUFFIX = "_night"
# Sibling bundle for an emissive map that glows on the lit side too, such as
# the lava of an artist's impression. Same shape as `_night`.
GLOW_SUFFIX = "_glow"
# Sibling bundle for a displacement/height map (LRO LOLA, USGS DEMs). The
# renderer drives `displacementMap` from it, scaled by the km range in metadata.
DISPLACEMENT_SUFFIX = "_displacement"

# Cubemap face order, matching Three.js' CubeTextureLoader expectation
# (+X, -X, +Y, -Y, +Z, -Z).
SKYBOX_FACES = ("px", "nx", "py", "ny", "pz", "nz")
# py360convert.e2c with cube_format="dict" returns Front/Right/Back/Left/Up/Down
# keys (yaw=0 → F; +x → R; +y → U; etc.). This maps each onto its WebGL axis
# label so the on-disk filenames stay aligned with cubemap-sampler conventions.
# Renderer-side RA/dec orientation can apply a rotation if needed.
PY360_TO_FACE = {"R": "px", "L": "nx", "U": "py", "D": "ny", "F": "pz", "B": "nz"}
# Per-face edge length for each tier. UASTC 4K/face would be the eventual
# target; for WebP we keep the same dims and rely on the size cap.
SKYBOX_TIER_SIZES = {"low": 2048, "high": 4096}
# The map without the bright stars, as the glow reads it past the solar
# system: 0.35 degrees a texel, wider than the parallax of the bright stars
# there. One tier, the size the glow reads, so the client fetches no more.
STARLESS_TIER_SIZES = {"glow": 256}
# Tier sizes of each cube type.
CUBEMAP_TIER_SIZES = {
    "cubemap_skybox": SKYBOX_TIER_SIZES,
    "cubemap_starless": STARLESS_TIER_SIZES,
}
# Exposure pre-multiplier applied before Reinhard tonemap. The SVS Deep Star
# Maps EXR has bright stars sitting well above 1.0; bumping exposure brings
# the Milky Way out of the toe before the tonemap squashes the dynamic range.
SKYBOX_EXPOSURE = 4.0
# Source-to-output downsample ratio applied while streaming the EXR. The
# SVS Deep Star Maps 2020 source is 65536×32768 — far above what a 4K-per-face
# cubemap can resolve. Box-averaging 4:1 in each axis lands the working
# equirect at 16384×8192 (~45 px/deg), matching a 4K cube face's angular
# sampling density and keeping the uint8 buffer at ~384 MiB.
SKYBOX_DOWNSAMPLE = 4

WEBP_MAX = 16383  # WebP hard limit per dimension
EXPORT_SIZES = [2048, 8192]  # intermediate sizes to generate for large images

# Upper-bound lookup: (max_dim, tier_name, size_target)
SIZE_TARGETS = [
    (2048, "low", 300 * 1024),
    (8192, "medium", 2 * 1024 * 1024),
    (WEBP_MAX, "high", 6 * 1024 * 1024),
]

# Hard file-size cap, enforced after save. Cloudflare Pages rejects individual
# files over 25 MiB, so high-detail textures (Mercury MDIS, Bennu, Mars Viking)
# need to shrink or re-encode at lower quality to land below this. 23 MiB
# leaves 2 MiB of headroom for upload-wrapper overhead.
MAX_FILE_BYTES = 24 * 1024 * 1024
MIN_QUALITY = 60  # webp artifacts become visible on textures below this
SHRINK_RATIO = 0.85  # how much to downscale per iteration when quality floor is hit
MIN_DIM_AFTER_SHRINK = 4096  # stop shrinking below this — below the medium tier

IMAGE_EXTS = {".tif", ".tiff", ".png", ".jpg", ".jpeg"}

# Tile pyramids (see tiles.py). The descriptor is build metadata, so it sits in
# the export's mirror; the tiles sit in their own tree.
TILES_SUBPATH = "v1/tiles"
TILES_PROCESSED_DIR = TILES_DIR / TILES_SUBPATH
TILES_METADATA_DIR = EXPORT_DIR / TILES_SUBPATH
TILE_SIZE = 1024
# Ground that a map has nothing for.
NO_DATA_RGB = (72, 72, 72)
# A source this little wider than a level is resampled down to it: one more
# level is four times the tiles for a few percent of detail.
TILE_LEVEL_SLACK = 0.1
# Degrees of latitude over which an inset fades into the map under it.
TILE_INSET_FEATHER_DEG = 1.0
# Blur that brings a brightness layer down to its colour base's resolution,
# in base pixels. Larger doubles the contrast both maps already share.
TILE_SHARPEN_SIGMA = 0.7
# Bounds on how far a brightness layer may darken or brighten the base.
TILE_SHARPEN_RANGE = (0.4, 2.5)
# Scale below which a patch takes all its detail from its own rasters, in
# pixels of the pyramid's finest level: wider than the distance between a
# feature on the map and the same one on a mosaic of another team.
PATCH_SIGMA = 16.0
# Site mosaics with their Sun's shading taken out (see deshade.py), by
# pyramid. Gigabytes each and slow to make, so kept, but only on this machine.
DESHADED_DIR = CACHE_DIR / "deshaded"
# Scanned charts drawn on the equirectangular grid (see charts.py).
CHARTS_DIR = CACHE_DIR / "charts"
# Largest source a build decodes whole, in bytes once decoded. Sources stored
# as plain samples are read in bands and have no limit.
TILE_MAX_LOAD_BYTES = 4 << 30
# Lossless effort. Higher settings take 15 times longer for under 2%.
TILE_LOSSLESS_KWARGS = {"lossless": True, "method": 4, "quality": 75}
# WebP alpha quality of a tile whose alpha holds a mask: 12 levels. A lake
# shore at full precision takes several times the bytes of the colour.
TILE_ALPHA_QUALITY = 50
# Earth's quarterly pyramid, and the launch sites drawn into it: its alpha
# grades sea ice and shallow water, which 12 levels band.
EARTH_ALPHA_QUALITY = 80
# Exponent of the curve that holds the star map's linear light in the bytes
# of a tile: light = (byte / 255) ** gamma. Half the bytes are for light under
# 1/16, where the Milky Way is.
SKY_TILE_GAMMA = 4.0
