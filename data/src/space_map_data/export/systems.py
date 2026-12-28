"""Write per-system metadata: systems/{barycenter_id}.json.

Each file contains texture tier info and orientation data for bodies in that
planetary system.
"""

import csv
import logging
from collections import Counter
from collections.abc import Callable, Collection, Container, Iterator
from dataclasses import dataclass, fields
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, NamedTuple

import orjson
from sqlalchemy import select
from sqlalchemy.orm import Session

from space_map_data.constants.manifests import check_observers
from space_map_data.constants.manifests.textures import ALT_INFIX, LAYER_INFIX
from space_map_data.constants.measured_shapes import (
    measured_orientations,
    measured_radii,
)
from space_map_data.constants.orientation import (
    ORIENTATION_SOURCE_LIGHTCURVE,
    ORIENTATION_SOURCE_PCK,
)
from space_map_data.download.providers.images import earth_cloud_model
from space_map_data.export.disk_photometry import lunar_weight_scale
from space_map_data.export.in_place import patch_global_bundles, refresh_versions
from space_map_data.export.quantities import UnitConverter
from space_map_data.export.sidecar_io import mirror_path
from space_map_data.export.small_body_color import (
    albedo_beyond_hex,
    resolve_major_body_color,
    resolve_small_body_color,
)
from space_map_data.export.wikidata import WikidataEntityCache
from space_map_data.ingest.providers.models.bundle import read_bundle
from space_map_data.models.object import Object, ObjectType
from space_map_data.utils.paths import DOWNLOAD_DIR, EXPORT_DIR

if TYPE_CHECKING:
    from space_map_data.export.objects.body_radius import BodyRadii

logger = logging.getLogger(__name__)

_TOP_LEVEL_NAIF_IDS = {0, 10}  # SSB and Sun

# `textures/stars/`: the cubemap skybox bundle behind the whole scene, not tied
# to any NAIF body.
_SKYBOX_DIR = "stars"
# The same sky without its bright stars, which the glow reads past the solar
# system, where the stars draw as points.
_STARLESS_DIR = "stars_starless"

# Object types that belong in planetary systems
_SYSTEM_TYPES = frozenset(
    {
        ObjectType.star,
        ObjectType.planet,
        ObjectType.dwarf_planet,
        ObjectType.moon,
        ObjectType.barycenter,
    }
)


def _read_orientation_csv(csv_path: Path, source: str) -> dict[int, dict]:
    result: dict[int, dict] = {}
    with csv_path.open(newline="") as f:
        for row in csv.DictReader(f):
            result[int(row["naif_id"])] = {
                "pole_ra_0": float(row["pole_ra_0"]),
                "pole_ra_1": float(row["pole_ra_1"]),
                "pole_dec_0": float(row["pole_dec_0"]),
                "pole_dec_1": float(row["pole_dec_1"]),
                "w0": float(row["w0"]),
                "w1": float(row["w1"]),
                "w2": float(row["w2"]),
                "source": source,
            }
    return result


def load_orientation(download_dir: Path) -> dict[int, dict]:
    """Orientation polynomials: SPICE PCK merged with DAMIT lightcurve spin and
    the published poles of the small bodies no kernel covers. PCK wins where
    both exist; each record names its own ``source`` so the frontend credits it
    right.
    """
    tables = download_dir / "derived" / "position" / "tables"
    csv_path = tables / "orientation.csv"
    if not csv_path.exists():
        logger.warning("No orientation CSV at %s", csv_path)
        result: dict[int, dict] = {}
    else:
        result = _read_orientation_csv(csv_path, ORIENTATION_SOURCE_PCK)

    damit_path = download_dir / "derived" / "models" / "damit_orientation.csv"
    if damit_path.exists():
        damit = _read_orientation_csv(damit_path, ORIENTATION_SOURCE_LIGHTCURVE)
        added = sum(1 for naif in damit if naif not in result)
        result = {**damit, **result}  # PCK entries override DAMIT
        logger.info("Merged %d DAMIT spin-orientation records", added)

    measured = measured_orientations()
    added = sum(1 for naif in measured if naif not in result)
    result = {**measured, **result}
    logger.info("Merged %d published spin-orientation records", added)

    by_source = Counter(record["source"] for record in result.values())
    logger.info("Loaded %d orientation records %s", len(result), dict(by_source))
    return result


def load_nut_prec(download_dir: Path) -> dict[int, dict[str, list[float]]]:
    """Load NUT_PREC coefficient arrays per body.

    Returns {naif_id: {"ra": [...], "dec": [...], "pm": [...]}}.
    """
    json_path = download_dir / "derived" / "position" / "tables" / "nut_prec.json"
    if not json_path.exists():
        logger.warning("No nut_prec JSON at %s", json_path)
        return {}
    raw = orjson.loads(json_path.read_bytes())
    result = {int(naif_id): coeffs for naif_id, coeffs in raw.items()}
    logger.info("Loaded NUT_PREC coefficients for %d bodies", len(result))
    return result


def load_nut_prec_angles(download_dir: Path) -> dict[int, list[float]]:
    """Load NUT_PREC_ANGLES per owner (planetary system barycenter).

    Returns {owner_naif_id: [θ₀_1, θ₁_1, θ₀_2, θ₁_2, ...]} (deg, deg/century).
    """
    json_path = (
        download_dir / "derived" / "position" / "tables" / "nut_prec_angles.json"
    )
    if not json_path.exists():
        logger.warning("No nut_prec_angles JSON at %s", json_path)
        return {}
    raw = orjson.loads(json_path.read_bytes())
    result = {int(owner): vals for owner, vals in raw.items()}
    logger.info("Loaded NUT_PREC_ANGLES for %d owners", len(result))
    return result


def load_nut_prec_phase_degrees(download_dir: Path) -> dict[int, int]:
    """Load the phase polynomial degree per owner that the PCK sets.

    Returns {owner_naif_id: degree}. An owner that is absent has degree 1.
    The file is required: without it, the angles of an owner with a higher
    degree would be read in the wrong groups.
    """
    json_path = (
        download_dir / "derived" / "position" / "tables" / "nut_prec_phase_degree.json"
    )
    raw = orjson.loads(json_path.read_bytes())
    return {int(owner): degree for owner, degree in raw.items()}


def texture_attribution(meta: dict) -> dict:
    """Extract the user-facing attribution subset from a texture metadata dict."""
    result = {
        "source": meta["source"],
        "organisation": meta["organisation"],
        "type": meta["type"],
    }
    if meta.get("license") is not None:
        result["license"] = meta["license"]
    # Who may serve this map. Absent means anyone; the renderer reads it to
    # decide whether an embed may ask for the picture at all.
    if meta.get("distribution") is not None:
        result["distribution"] = meta["distribution"]
    # An artist made the map. The site says so beside it.
    if meta.get("artist_impression"):
        result["artist_impression"] = True
    if meta.get("attribution") is not None:
        result["attribution"] = meta["attribution"]
    if meta.get("description") is not None:
        result["description"] = meta["description"]
    if meta.get("frames") is not None:
        result["frames"] = meta["frames"]
    if meta.get("tiles") is not None:
        result["tiles"] = tiles_block(meta["tiles"])
    return result


def _with_tiles(out_dir: Path, bundle_id: str, meta: dict) -> dict:
    """``meta`` with its bundle's tile-pyramid descriptor under ``tiles``, when
    one is built, and the same for its ``stack``. Ingest writes the two files
    separately."""
    tiles_file = mirror_path(out_dir / "tiles" / bundle_id / "metadata.json")
    if tiles_file.exists():
        meta["tiles"] = orjson.loads(tiles_file.read_bytes())
    if (stack := meta.get("stack")) is not None:
        _with_tiles(out_dir, stack["id"], stack)
    return meta


# What the renderer needs of a patch: where its tiles are, and its credit.
_PATCH_KEYS = (
    "id",
    "cap",
    "min_level",
    "max_level",
    "map_levels",
    "x",
    "y",
    "rows",
    "version",
    "source",
    "organisation",
    "license",
    "attribution",
    "structures",
)


def tiles_block(meta: dict) -> dict:
    """The ``tiles`` block inside a layer's block: the same layer as a tile
    pyramid, as fine as its source.

    It carries its own credit, since the pyramid may come from another source
    than the tiers. URLs, on the tile host:
    ``/v1/tiles/{tiles.id}/{z}/{x}/{y}.webp?v={tiles.version}``, with a
    ``{NN}/`` frame directory before ``{z}`` when ``frames`` is set.
    ``ocean`` is set on a sparse pyramid: the sRGB colour of the tiles that it
    leaves out, which ``presence.bin`` beside ``{z}`` lists.
    ``null_km`` is set on a height pyramid with gaps, whose pixels with no height
    have a blue of 255: the height the globe stands at there.
    ``light_gamma`` is set on the star map's pyramid, whose tiles hold linear
    light: ``light = (byte / 255) ** light_gamma``.
    ``since`` is set on the cloud tiles, which have a pyramid per snapshot, in
    ``{YYYYMMDDHH}/``: the first snapshot that has one.
    """
    block: dict = {
        "id": meta["id"],
        "tile_size": meta["tile_size"],
        "max_level": meta["max_level"],
        "version": meta["version"],
        "source": meta["source"],
        "organisation": meta["organisation"],
    }
    if "displacement_scale_km" in meta:
        block["scale_km"] = meta["displacement_scale_km"]
        block["bias_km"] = meta["displacement_bias_km"]
    for key in (
        "null_km",
        "frames",
        "alpha",
        "ocean",
        "light_gamma",
        "since",
        "license",
        "distribution",
        "attribution",
    ):
        if meta.get(key) is not None:
            block[key] = meta[key]
    if meta.get("artist_impression"):
        block["artist_impression"] = True
    if meta.get("patches"):
        block["patches"] = [
            {key: patch[key] for key in _PATCH_KEYS if patch.get(key) is not None}
            for patch in meta["patches"]
        ]
        for patch in block["patches"]:
            if standing := patch.get("structures"):
                patch["structures"] = {
                    key: standing[key] for key in ("version", "credits")
                }
    return block


def _observers(meta: dict) -> list[dict]:
    """The spacecraft behind a map as it is drawn: those of its pyramid, which
    can have a sharper source, else those of its tiers."""
    shown = (meta.get("tiles") or {}).get("observers") or meta.get("observers")
    out = []
    for observer in check_observers({"observers": shown}, meta["id"]):
        ref: dict = {"id": observer.id} if observer.id else {"group": observer.group}
        if observer.instrument is not None:
            ref["instrument"] = observer.instrument
        if observer.partial:
            ref["partial"] = True
        out.append(ref)
    return out


def layer_identity(meta: dict) -> dict:
    """`kind` and `name` of an instrument layer, empty for another map."""
    layer = meta.get("layer") or {}
    return {key: layer[key] for key in ("kind", "name") if key in layer}


def _map_type(meta: dict) -> str:
    """What a layer shows, in one word for all worlds. Its `name` can differ
    between two worlds, as it also picks the hint."""
    _, infix, variant = meta["id"].partition(LAYER_INFIX)
    return variant if infix else "elevation"


def _relief_block(meta: dict) -> dict:
    """The entry of `layers` for a height map that is a layer too. The
    renderer colours the heights of the body's `displacement` block with
    `scale`, so it has no tiers or tiles of its own."""
    block = _map_block(meta)
    block.pop("tiles", None)
    return {
        "id": meta["id"],
        "from": "displacement",
        "map_type": _map_type(meta),
        **meta["layer"],
        **block,
    }


def _map_block(meta: dict) -> dict:
    """The credit of a surface map and the spacecraft that made it."""
    block = texture_attribution(meta)
    if observers := _observers(meta):
        block["observers"] = observers
    return block


def _variant_block(meta: dict) -> dict:
    """An entry of `alternates` or `layers`. It has its own bundle id and
    tiers, as the renderer builds the URLs of the map from them. A layer has
    its `map_type`, `kind`, `name` and `scale` too."""
    layer = meta.get("layer")
    return {
        "id": meta["id"],
        "tiers": _tiers_from_meta(meta),
        **({"fallback_only": True} if meta.get("fallback_only") else {}),
        **({"map_type": _map_type(meta), **layer} if layer else {}),
        **_map_block(meta),
    }


def _tiers_from_meta(meta: dict) -> list[str]:
    """Sorted tier names for a textured body, normalized across the three
    metadata layouts (single-frame, monthly, cloud-overlay) so the frontend's
    URL builder doesn't have to care which one it's reading.
    """
    if meta.get("type") == "clouds_overlay":
        return sorted(meta.get("tiers") or [])
    exports = meta.get("exports") or {}
    if meta.get("type") == "cylindrical_monthly":
        first_frame = next(iter(exports.values()), {})
        return sorted(first_frame.keys())
    return sorted(exports.keys())


def load_texture_metadata(out_dir: Path) -> dict[str, dict]:
    """{object_id: metadata_dict} for surface textures; sibling overlay bundles
    are filtered out (`TextureLayers.load` reads those).

    Body ids come from ``out_dir/textures``, but metadata.json is read from
    the mirror dir — ingest writes those two paths separately.
    """
    textures_dir = out_dir / "textures"
    result: dict[str, dict] = {}
    if not textures_dir.exists():
        return result
    for body_dir in textures_dir.iterdir():
        if (
            not body_dir.is_dir()
            or ALT_INFIX in body_dir.name
            or LAYER_INFIX in body_dir.name
            or body_dir.name.endswith(tuple(suffix for suffix, _ in _SIBLINGS.values()))
        ):
            continue
        meta_file = mirror_path(body_dir / "metadata.json")
        if meta_file.exists():
            result[body_dir.name] = _with_tiles(
                out_dir, body_dir.name, orjson.loads(meta_file.read_bytes())
            )
    logger.info("Loaded texture metadata for %d bodies", len(result))
    return result


def _load_variants(
    out_dir: Path,
) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    """The maps beside each body's best, as ``{body id: [metadata, ...]}``
    sorted by bundle id: the fallbacks of a viewer that may not serve the best
    map, then the instrument layers."""
    textures_dir = out_dir / "textures"
    alternates: dict[str, list[dict]] = {}
    instruments: dict[str, list[dict]] = {}
    if not textures_dir.exists():
        return alternates, instruments
    for body_dir in sorted(textures_dir.iterdir()):
        for infix, found in ((ALT_INFIX, alternates), (LAYER_INFIX, instruments)):
            body_id, infix_found, _ = body_dir.name.partition(infix)
            if not infix_found or not body_dir.is_dir():
                continue
            meta_file = mirror_path(body_dir / "metadata.json")
            if meta_file.exists():
                meta = orjson.loads(meta_file.read_bytes())
                found.setdefault(body_id, []).append(
                    _with_tiles(out_dir, body_dir.name, meta)
                )
    logger.info(
        "Loaded alternate maps for %d bodies, instrument layers for %d",
        len(alternates),
        len(instruments),
    )
    return alternates, instruments


def _load_sibling(out_dir: Path, suffix: str, label: str) -> dict[str, dict]:
    """{host body id: metadata} for the ``<host id><suffix>`` sibling bundles.
    The bundle id stays in the metadata's own ``id`` for URL composition."""
    textures_dir = out_dir / "textures"
    result: dict[str, dict] = {}
    if not textures_dir.exists():
        return result
    for body_dir in textures_dir.iterdir():
        if not body_dir.is_dir() or not body_dir.name.endswith(suffix):
            continue
        meta_file = mirror_path(body_dir / "metadata.json")
        if meta_file.exists():
            result[body_dir.name.removesuffix(suffix)] = _with_model_credit(
                _with_tiles(
                    out_dir, body_dir.name, orjson.loads(meta_file.read_bytes())
                )
            )
    logger.info("Loaded %s metadata for %d bodies", label, len(result))
    return result


def _with_model_credit(meta: dict) -> dict:
    """``meta`` credited with the models of the model pictures its ``stack``
    exports. The stored credit is the satellite's alone: code without the
    stacked set rewrites it and keeps ``stack``."""
    model = (meta.get("stack") or {}).get("model")
    if model is None:
        return meta
    recorded = meta["stack"]["model_digests"]
    names = {name for frame in model["frames"] for name in recorded[frame]["models"]}
    credits = [meta.get("attribution"), earth_cloud_model.credit(names)]
    meta["attribution"] = ". ".join(filter(None, credits)) or None
    organisations = meta["organisation"].split(", ")
    organisations += [
        m.organisation
        for m in earth_cloud_model.MODELS.values()
        if m.name in names and m.organisation not in organisations
    ]
    meta["organisation"] = ", ".join(organisations)
    return meta


def clouds_block(meta: dict) -> dict:
    """Per-body ``clouds`` block for systems/{bary}.json and object detail.

    URLs: ``/v1/textures/{clouds.id}/{tier}_{frame}.webp``.

    ``frames`` lists only the snapshots that differ from the one before them,
    so each is the start of the span it covers. ``coverage`` gives the
    ``[first, last]`` slot of every run where snapshots exist at all — between
    those runs there is no data, and no frame should be held across the gap.
    A static bundle is one frame with no runs, and carries no ``coverage``.

    These keys describe the older layout of the tiers and tiles, which deployed
    readers decode. ``stack`` describes the snapshots of ``frames`` that have
    the height of their cloud tops in the stacked layout, 0 to ``height_km``,
    below the opacity (see ``cloud_tiles``): its own ``id``, ``tiers``,
    ``frames`` (a subset of the bundle's) and ``tiles``. A frame outside
    ``stack.frames`` draws from the older set. Its ``model`` is set where
    slots have a picture of the model's cloud layers, ``model_{frame}.webp``
    in the same folder: its ``frames`` lists them (see ``earth_cloud_model``).
    The rest, credit and ``coverage`` included, is that of the bundle; the
    credit names the models of the model pictures.
    """
    block: dict = {
        "id": meta["id"],
        "tiers": _tiers_from_meta(meta),
        "frames": list(meta.get("frames") or []),
        "source": meta["source"],
        "organisation": meta["organisation"],
        "type": meta["type"],
    }
    coverage = [list(span) for span in meta.get("coverage") or []]
    if coverage:
        block["coverage"] = coverage
    if meta.get("license") is not None:
        block["license"] = meta["license"]
    if meta.get("attribution") is not None:
        block["attribution"] = meta["attribution"]
    if meta.get("artist_impression"):
        block["artist_impression"] = True
    if meta.get("description") is not None:
        block["description"] = meta["description"]
    if meta.get("tiles") is not None:
        block["tiles"] = tiles_block(meta["tiles"])
    if (stack := meta.get("stack")) is not None:
        block["stack"] = {
            "id": stack["id"],
            "tiers": sorted(stack["tiers"]),
            "frames": list(stack["frames"]),
            "height_km": stack["height_km"],
        }
        if stack.get("model") is not None:
            block["stack"]["model"] = stack["model"]
        if stack.get("tiles") is not None:
            block["stack"]["tiles"] = tiles_block(stack["tiles"])
    return block


def specular_block(meta: dict) -> dict:
    """Per-body ``specular`` block for systems/{bary}.json.

    URLs: ``/v1/textures/{specular.id}/{tier}.webp`` (single-frame).
    """
    block: dict = {
        "id": meta["id"],
        "tiers": _tiers_from_meta(meta),
        "source": meta["source"],
        "organisation": meta["organisation"],
        "type": meta["type"],
    }
    if meta.get("license") is not None:
        block["license"] = meta["license"]
    if meta.get("attribution") is not None:
        block["attribution"] = meta["attribution"]
    if meta.get("artist_impression"):
        block["artist_impression"] = True
    if meta.get("description") is not None:
        block["description"] = meta["description"]
    if meta.get("tiles") is not None:
        block["tiles"] = tiles_block(meta["tiles"])
    return block


def night_block(meta: dict) -> dict:
    """Per-body ``night`` or ``glow`` block for systems/{bary}.json. The
    renderer draws night lights on the unlit side and a glow on both sides.

    URLs: ``/v1/textures/{block.id}/{tier}.webp`` (single-frame).
    """
    block: dict = {
        "id": meta["id"],
        "tiers": _tiers_from_meta(meta),
        "source": meta["source"],
        "organisation": meta["organisation"],
        "type": meta["type"],
    }
    if meta.get("license") is not None:
        block["license"] = meta["license"]
    if meta.get("attribution") is not None:
        block["attribution"] = meta["attribution"]
    if meta.get("artist_impression"):
        block["artist_impression"] = True
    if meta.get("description") is not None:
        block["description"] = meta["description"]
    if meta.get("tiles") is not None:
        block["tiles"] = tiles_block(meta["tiles"])
    return block


def displacement_block(meta: dict) -> dict:
    """Per-body ``displacement`` block for systems/{bary}.json.

    Carries id, tiers, and the km mapping (offset km = bias + scale·texel) the
    renderer needs to scale `displacementMap`. URLs: ``{displacement.id}/{tier}.webp``.
    """
    block: dict = {
        "id": meta["id"],
        "tiers": _tiers_from_meta(meta),
        "scale_km": meta["displacement_scale_km"],
        "bias_km": meta["displacement_bias_km"],
        "absolute_radius": meta.get("absolute_radius", False),
        **({"null_km": meta["null_km"]} if "null_km" in meta else {}),
        "source": meta["source"],
        "organisation": meta["organisation"],
        "type": meta["type"],
    }
    if meta.get("license") is not None:
        block["license"] = meta["license"]
    if meta.get("attribution") is not None:
        block["attribution"] = meta["attribution"]
    if meta.get("artist_impression"):
        block["artist_impression"] = True
    if meta.get("description") is not None:
        block["description"] = meta["description"]
    if meta.get("tiles") is not None:
        block["tiles"] = tiles_block(meta["tiles"])
    return block


# The sibling layers, in the order of the credits page: the suffix of their
# bundles (`<host id><suffix>`) and their block builder.
_SIBLINGS: dict[str, tuple[str, Callable[[dict], dict]]] = {
    "clouds": ("_clouds", clouds_block),
    "night": ("_night", night_block),  # e.g. NASA Black Marble
    "glow": ("_glow", night_block),  # e.g. the lava of an artist's impression
    "specular": ("_specular", specular_block),  # e.g. Earth's ocean mask
    "displacement": ("_displacement", displacement_block),  # e.g. LRO LOLA
}


@dataclass(frozen=True, kw_only=True)
class TextureLayers:
    """Every texture bundle of the export, by body id, as ingest wrote them.

    The extrasolar objects have no Object rows, so their maps are read from
    here by page id (`x-<host>-b-<n>`) and not through the DB. The fields
    are in the order of the credits page. ``instruments`` are the maps that
    the reader can choose. The ``layers`` of the payloads are these, then the
    height map where it is a layer too.
    """

    textures: dict[str, dict]
    alternates: dict[str, list[dict]]
    instruments: dict[str, list[dict]]
    clouds: dict[str, dict]
    night: dict[str, dict]
    glow: dict[str, dict]
    specular: dict[str, dict]
    displacement: dict[str, dict]

    SIBLINGS: ClassVar[tuple[str, ...]] = tuple(_SIBLINGS)
    # Every texture key of a planet object entry (`entry_blocks`).
    ENTRY_KEYS: ClassVar[tuple[str, ...]] = (
        "map_texture_available",
        "tiers",
        "texture",
        "alternates",
        "layers",
        *SIBLINGS,
    )

    @classmethod
    def load(cls, out_dir: Path) -> TextureLayers:
        alternates, instruments = _load_variants(out_dir)
        return cls(
            textures=load_texture_metadata(out_dir),
            alternates=alternates,
            instruments=instruments,
            **{
                layer: _load_sibling(out_dir, suffix, layer)
                for layer, (suffix, _) in _SIBLINGS.items()
            },
        )

    def items(self) -> Iterator[tuple[str, dict]]:
        """Each layer's name and its metadata by body id, in field order."""
        for f in fields(self):
            yield f.name, getattr(self, f.name)

    def map(self, fn: Callable[[str, dict], dict]) -> TextureLayers:
        """The layers with ``fn(name, metadata by body id)`` in each field."""
        return TextureLayers(**{name: fn(name, metas) for name, metas in self.items()})

    def body_ids(self) -> set[str]:
        """Every body with a bundle in any layer."""
        return set().union(*(metas for _, metas in self.items()))

    def planet_hosts(self) -> set[int]:
        """The host ids of the exoplanets with a bundle in any layer."""
        # The star-objects export imports this module.
        from space_map_data.export.objects.stars import PLANET_ID

        return {
            int(match["host"])
            for body_id in self.body_ids()
            if (match := PLANET_ID.match(body_id)) is not None
        }

    def map_blocks(self, body_id: str) -> dict:
        """`texture`, `alternates` and `layers` of a body, as in an object
        bundle. Empty for a body with no surface map."""
        meta = self.textures.get(body_id)
        if meta is None:
            return {}
        out: dict = {"texture": _map_block(meta)}
        for key, metas in (
            ("alternates", self.alternates),
            ("layers", self.instruments),
        ):
            if found := metas.get(body_id):
                out[key] = [_variant_block(m) for m in found]
        if relief := self._relief(body_id):
            out.setdefault("layers", []).append(_relief_block(relief))
        return out

    def _relief(self, body_id: str) -> dict | None:
        """The metadata of the body's height map, if it is a layer too."""
        meta = self.displacement.get(body_id)
        return meta if meta and meta.get("layer") else None

    def surface_blocks(self, body_id: str) -> dict:
        """`map_blocks` and the `tiers` of the surface map, as in a system
        file."""
        if not (blocks := self.map_blocks(body_id)):
            return {}
        return {"tiers": _tiers_from_meta(self.textures[body_id]), **blocks}

    def selectable_maps(self, served: Container[str]) -> dict[str, list[dict]]:
        """The maps of each body in ``served`` that has more than one, as in
        `surface-maps.json`: the default, the alternates that are more than a
        fallback, then the layers."""

        def row(role: str, meta: dict) -> dict:
            out = {"id": meta["id"], "role": role}
            if meta.get("layer"):
                out |= {"map_type": _map_type(meta), **layer_identity(meta)}
            if observers := _observers(meta):
                out["observers"] = observers
            if meta.get("distribution") is not None:
                out["distribution"] = meta["distribution"]
            if meta.get("artist_impression"):
                out["artist_impression"] = True
            return out

        out: dict[str, list[dict]] = {}
        for body_id in sorted(self.body_ids()):
            chosen = list(self.instruments.get(body_id, []))
            if relief := self._relief(body_id):
                chosen.append(relief)
            meta = self.textures.get(body_id)
            if meta is None or body_id not in served:
                if chosen:
                    logger.warning(
                        "%s has no served default map; dropping its layers %s",
                        body_id,
                        [layer["id"] for layer in chosen],
                    )
                continue
            others = [
                *(
                    row("alternate", m)
                    for m in self.alternates.get(body_id, [])
                    if not m.get("fallback_only")
                ),
                *(row("layer", m) for m in chosen),
            ]
            if others:
                out[body_id] = [row("default", meta), *others]
        return out

    def sibling_blocks(self, body_id: str) -> dict:
        """The block of each sibling layer of a body, as in a system file."""
        return {
            layer: block(meta)
            for layer, (_, block) in _SIBLINGS.items()
            if (meta := getattr(self, layer).get(body_id)) is not None
        }

    def blocks(self, body_id: str) -> dict:
        """Every texture key of a body, as in a system file."""
        return self.surface_blocks(body_id) | self.sibling_blocks(body_id)

    def entry_blocks(self, body_id: str) -> dict:
        """The texture keys of a planet object entry: `blocks` and
        `map_texture_available`."""
        out = self.blocks(body_id)
        if "texture" in out:
            out["map_texture_available"] = True
        return out


def load_skybox_metadata(out_dir: Path) -> dict | None:
    """The cubemap-skybox metadata dict, or None if no bundle is ingested. The
    starless bundle's metadata is under ``starless`` when it is ingested, and
    the descriptor of the star map's tile pyramid under ``tiles`` when it is
    built."""
    meta_file = mirror_path(out_dir / "textures" / _SKYBOX_DIR / "metadata.json")
    if not meta_file.exists():
        return None
    meta = _with_tiles(out_dir, _SKYBOX_DIR, orjson.loads(meta_file.read_bytes()))
    starless_file = mirror_path(out_dir / "textures" / _STARLESS_DIR / "metadata.json")
    if starless_file.exists():
        meta["starless"] = orjson.loads(starless_file.read_bytes())
    return meta


def skybox_block(meta: dict) -> dict:
    """Top-level ``skybox`` block for v1/metadata.json.

    URLs: ``/v1/textures/{skybox.id}/{tier}_{face}.webp``, and the same for
    ``skybox.starless``. ``exposure`` is the ``e`` of the faces' tonemap,
    ``e·light / (1 + e·light)``. ``skybox.tiles`` is the star map as a tile
    pyramid, in linear light: see ``tiles_block``.
    """
    block: dict = {
        "id": meta["id"],
        "type": meta["type"],
        "encoding": meta["encoding"],
        "frame": meta["frame"],
        "faces": list(meta["faces"]),
        "tiers": list(meta["tiers"]),
        "tier_face_size": dict(meta["tier_face_size"]),
        "exposure": meta["exposure"],
        "source": meta["source"],
        "organisation": meta["organisation"],
    }
    if meta.get("license") is not None:
        block["license"] = meta["license"]
    if meta.get("attribution") is not None:
        block["attribution"] = meta["attribution"]
    if meta.get("description") is not None:
        block["description"] = meta["description"]
    if meta.get("starless") is not None:
        starless = meta["starless"]
        block["starless"] = {
            "id": starless["id"],
            "tiers": list(starless["tiers"]),
            "tier_face_size": dict(starless["tier_face_size"]),
        }
    if meta.get("tiles") is not None:
        block["tiles"] = tiles_block(meta["tiles"])
    return block


def load_ring_metadata(out_dir: Path) -> dict[str, list[dict]]:
    """Load all per-bundle ring metadata.json files from the export tree.

    Returns {object_id: [metadata_dict, ...]} ordered inner → outer. Only
    bodies with at least one successfully ingested bundle are included; a
    body may own several radially disjoint ones (Saturn).
    """
    rings_dir = out_dir / "rings"
    result: dict[str, list[dict]] = {}
    if not rings_dir.exists():
        return result
    for body_dir in rings_dir.iterdir():
        if not body_dir.is_dir():
            continue
        for bundle_dir in sorted(p for p in body_dir.iterdir() if p.is_dir()):
            meta_file = mirror_path(bundle_dir / "metadata.json")
            if meta_file.exists():
                result.setdefault(body_dir.name, []).append(
                    orjson.loads(meta_file.read_bytes())
                )
    for metas in result.values():
        metas.sort(key=lambda m: float(m["inner_radius_km"]))
    logger.info(
        "Loaded ring metadata for %d bodies (%d bundles)",
        len(result),
        sum(len(m) for m in result.values()),
    )
    return result


def load_model_metadata(out_dir: Path) -> dict[str, dict]:
    """{slug: payload} for 3D models, read off each bundle's GLB (see
    ``models.bundle``), with each tier's ``size_bytes``.
    """
    models_dir = out_dir / "models"
    result: dict[str, dict] = {}
    if not models_dir.exists():
        return result
    for slug_dir in models_dir.iterdir():
        if slug_dir.is_dir() and (meta := read_bundle(slug_dir)) is not None:
            result[slug_dir.name] = meta
    logger.info("Loaded model metadata for %d slugs", len(result))
    return result


def ring_block(meta: dict) -> dict:
    """One entry of the per-body `rings` array for systems/{bary}.json and object
    detail. Fetched as ``/v1/rings/{body_id}/{strip}``.
    """
    bundle = meta.get("bundle", "primary")
    block = {
        "bundle": bundle,
        # Every work behind the bundle, each with its own contribution note.
        "sources": meta["sources"],
        "inner_radius_km": float(meta["inner_radius_km"]),
        "outer_radius_km": float(meta["outer_radius_km"]),
        "sample_count": int(meta["sample_count"]),
        # Stored channel value × intensity_scale = physical value; synthetic
        # tenuous systems are normalised so 8-bit survives τ ~1e-6.
        "intensity_scale": float(meta.get("intensity_scale", 1.0)),
        # 0 = flat rings (no thickness row); else km per unit of that row.
        "thickness_scale_km": float(meta.get("thickness_scale_km", 0.0)),
        "color_space": meta.get("color_space", "srgb"),
        "strip": f"{bundle}/{meta['strip']['file']}",
        "strip_height": int(meta["strip"]["height"]),
        "strip_rows": meta["strip"]["rows"],
    }
    if meta.get("description") is not None:
        block["description"] = meta["description"]
    return block


class RadiusTable(NamedTuple):
    """The triaxial radii (km, body-fixed X, Y, Z) by NAIF id."""

    radii: dict[int, dict]
    # The file name of the kernel that sets each radius of radii.csv.
    kernels: dict[int, str]


def load_radii(download_dir: Path) -> RadiusTable:
    """Load SPICE radii.csv merged with the measured ellipsoids of the small
    bodies no kernel covers. PCK radii win where both exist."""
    csv_path = download_dir / "derived" / "position" / "tables" / "radii.csv"
    radii: dict[int, dict] = dict(measured_radii())
    kernels: dict[int, str] = {}
    if not csv_path.exists():
        logger.warning("No radii CSV at %s", csv_path)
        return RadiusTable(radii, kernels)
    with csv_path.open(newline="") as f:
        for row in csv.DictReader(f):
            naif_id = int(row["naif_id"])
            radii[naif_id] = {
                "a": float(row["radius_a_km"]),
                "b": float(row["radius_b_km"]),
                "c": float(row["radius_c_km"]),
            }
            kernels[naif_id] = row["kernel"]
    logger.info("Loaded %d radii records", len(radii))
    return RadiusTable(radii, kernels)


class GmTable(NamedTuple):
    """The GMs (km^3/s^2) of gm.csv by NAIF id."""

    gms: dict[int, float]
    # The file name of the kernel that sets each GM.
    kernels: dict[int, str]
    # The GM and kernel of the primary alone, where gms holds a binary system.
    primaries: dict[int, tuple[float, str]]


def load_gms(download_dir: Path) -> GmTable:
    """Load SPICE gm.csv. Its naif-0 row is the Sun's GM (`extract_gms`)."""
    csv_path = download_dir / "derived" / "position" / "tables" / "gm.csv"
    if not csv_path.exists():
        logger.warning("No GM CSV at %s", csv_path)
        return GmTable({}, {}, {})
    gms: dict[int, float] = {}
    kernels: dict[int, str] = {}
    primaries: dict[int, tuple[float, str]] = {}
    with csv_path.open(newline="") as f:
        for row in csv.DictReader(f):
            naif_id = int(row["naif_id"])
            gms[naif_id] = float(row["gm_km3_s2"])
            kernels[naif_id] = row["kernel"]
            if row["primary_gm_km3_s2"]:
                primaries[naif_id] = (
                    float(row["primary_gm_km3_s2"]),
                    row["primary_kernel"],
                )
    logger.info("Loaded %d GM records", len(gms))
    return GmTable(gms, kernels, primaries)


def planet_elements_path(download_dir: Path) -> Path:
    """The file that `fetch_planet_elements` writes at download time."""
    return download_dir / "derived" / "position" / "tables" / "planet_elements.json"


def load_planet_elements(download_dir: Path) -> dict[int, dict]:
    """Mean planet elements (Horizons) → {naif_id: {"a": AU, "i": deg, "e"}}.

    The major planets have no SBDB row, so the minimap and the planet family
    rules read them here.
    """
    path = planet_elements_path(download_dir)
    if not path.exists():
        logger.warning("No planet elements JSON at %s", path)
        return {}
    data = orjson.loads(path.read_bytes())
    result = {int(k): {"a": v["a"], "i": v["i"], "e": v["e"]} for k, v in data.items()}
    logger.info("Loaded %d planet element records", len(result))
    return result


def write_systems_global(
    out_dir: Path,
    gms: dict[int, float],
    nut_prec_angles: dict[int, list[float]],
    nut_prec_phase_degrees: dict[int, int],
) -> None:
    """Write the always-loaded `systems/global.json` lookup file.

    The frontend needs it for every system. `gm` is the full GM table, for the
    chebyshev trail-buffer period estimates. `nut_prec_angles` pairs with the
    per-body `nut_prec` in the per-system files. `nut_prec_phase_degree` gives
    the polynomial degree of those angles, for the owners where it is not 1.
    """
    if not gms and not nut_prec_angles:
        return
    systems_dir = out_dir / "systems"
    systems_dir.mkdir(parents=True, exist_ok=True)
    payload: dict[str, dict] = {}
    if gms:
        payload["gm"] = {str(naif_id): gm for naif_id, gm in sorted(gms.items())}
    if nut_prec_angles:
        payload["nut_prec_angles"] = {
            str(owner): vals for owner, vals in sorted(nut_prec_angles.items())
        }
    if nut_prec_phase_degrees:
        payload["nut_prec_phase_degree"] = {
            str(owner): degree
            for owner, degree in sorted(nut_prec_phase_degrees.items())
        }
    (systems_dir / "global.json").write_bytes(orjson.dumps(payload))
    logger.info(
        "Wrote systems/global.json (%d GMs, %d nut_prec_angles owners)",
        len(gms),
        len(nut_prec_angles),
    )


def write_system_metadata(
    session: Session,
    out_dir: Path,
    orientation: dict[int, dict],
    body_radii: BodyRadii,
    nut_prec: dict[int, dict[str, list[float]]],
    layers: TextureLayers,
    ring_metadata: dict[str, list[dict]],
    planet_pages: Collection[str],
) -> None:
    """Generate one metadata file per planetary system, and
    `surface-maps.json`, the index of the bodies with a choice of maps.
    ``planet_pages`` are the ids of the served pages of the exoplanets with a
    map, which have no Object row.

    Each system file is keyed by body ID and contains texture tiers (if
    available) and orientation data (if available from SPICE PCK).
    """
    mapped = session.scalars(select(Object.id).where(Object.map_texture_available))
    maps = layers.selectable_maps({*mapped, *planet_pages})
    (out_dir / "surface-maps.json").write_bytes(orjson.dumps(maps))
    logger.info("Wrote surface-maps.json (%d bodies)", len(maps))

    # Build barycenter Object.id set (planetary system barycenters parented
    # directly on SSB / Sun).
    top_level_ids = [f"naif-{n}" for n in _TOP_LEVEL_NAIF_IDS]
    barycenters = (
        session.query(Object)
        .filter(
            Object.object_type == ObjectType.barycenter.value,
            Object.parent_id.in_(top_level_ids),
            Object.naif_id.not_in(list(_TOP_LEVEL_NAIF_IDS)),
        )
        .all()
    )
    bary_ids: set[str] = {b.id for b in barycenters}

    # Map child Object.id -> barycenter Object.id (one level down — e.g.
    # naif-399 (Earth) → naif-3 (EMB)).
    child_to_bary: dict[str, str] = {}
    for bary in barycenters:
        children = session.query(Object).filter(Object.parent_id == bary.id).all()
        for child in children:
            child_to_bary[child.id] = bary.id

    # Not just textured bodies — anything that belongs in a planetary system.
    system_bodies = (
        session.query(Object)
        .filter(Object.object_type.in_([t.value for t in _SYSTEM_TYPES]))
        .all()
    )

    systems: dict[str, list[Object]] = {}
    for obj in system_bodies:
        if obj.parent_id in bary_ids:
            sys_id = obj.parent_id
        elif obj.parent_id in child_to_bary:
            sys_id = child_to_bary[obj.parent_id]
        elif obj.id in bary_ids:
            # The barycenter itself
            sys_id = obj.id
        else:
            continue  # top-level or not in a system
        assert sys_id is not None
        systems.setdefault(sys_id, []).append(obj)

    systems_dir = out_dir / "systems"
    systems_dir.mkdir(parents=True, exist_ok=True)
    for sys_id, objs in systems.items():
        bodies: dict[str, dict] = {}
        for obj in objs:
            entry: dict = {}

            if obj.map_texture_available:
                if surface := layers.surface_blocks(obj.id):
                    entry.update(surface)
                else:
                    logger.warning(
                        "Texture metadata missing for %s (system %s), skipping tiers",
                        obj.id,
                        sys_id,
                    )

            if obj.naif_id is not None and obj.naif_id in orientation:
                entry["orientation"] = orientation[obj.naif_id]

            # Paired with the global nut_prec_angles.json.
            if obj.naif_id is not None and obj.naif_id in nut_prec:
                entry["nut_prec"] = nut_prec[obj.naif_id]

            # km, along body-fixed X, Y, Z: the size that the panel shows, so
            # the mesh is not a placeholder kernel's where a paper measured it.
            if (size := body_radii.of(obj)) is not None:
                entry["radii"] = size.axes()

            # As on the object. Here too, so that a body that is not in focus
            # draws its ground and its planetshine at the right brightness.
            if obj.object_type in (ObjectType.planet, ObjectType.moon):
                surface = resolve_major_body_color(obj.naif_id)
                if surface.color is not None:
                    entry["color"] = surface.color
                if surface.geometric_albedo is not None:
                    entry["geometric_albedo"] = surface.geometric_albedo
            elif obj.sbdb is not None:
                sbdb = obj.sbdb
                surface = resolve_small_body_color(
                    obj.id, sbdb.spkid, sbdb.spec_B or sbdb.spec_T, sbdb.albedo
                )
                if surface.color is not None:
                    entry["color"] = surface.color
                if (albedo := albedo_beyond_hex(surface)) is not None:
                    entry["geometric_albedo"] = albedo
            weight_scale = lunar_weight_scale(obj.id)
            if weight_scale is not None:
                entry["lunar_weight_scale"] = weight_scale

            # Ring profile bundles, inner → outer.
            if obj.has_rings:
                metas = ring_metadata.get(obj.id)
                if metas:
                    entry["rings"] = [ring_block(m) for m in metas]
                else:
                    logger.warning(
                        "Ring metadata missing for %s (system %s), skipping",
                        obj.id,
                        sys_id,
                    )

            entry.update(layers.sibling_blocks(obj.id))

            if entry:
                bodies[obj.id] = entry

        if bodies:
            (systems_dir / f"{sys_id}.json").write_bytes(orjson.dumps(bodies))
            logger.info("System metadata %s: %d bodies", sys_id, len(bodies))


def _restate(data: dict, blocks: dict, keys: tuple[str, ...]) -> bool:
    """Set each of ``keys`` on ``data`` as in ``blocks``, and drop it when
    ``blocks`` has none. Returns whether ``data`` changed."""
    changed = False
    for key in keys:
        if data.get(key) == blocks.get(key):
            continue
        if key in blocks:
            data[key] = blocks[key]
        else:
            del data[key]
        changed = True
    return changed


def patch_object_bundles(out_dir: Path, layers: TextureLayers) -> int:
    """Restate the texture blocks on the global object bundles, in place.

    The bundles mirror the system files, and for a small body outside every
    system they are the only copy the renderer reads. A planet entry gets
    every texture key, from the builder of the star-objects export. Returns
    how many bundle files changed.
    """
    # The star-objects export imports this module.
    from space_map_data.export.objects.stars import PLANET_ID

    def patch(body_id: str, data: dict) -> bool:
        if PLANET_ID.match(body_id):
            return _restate(
                data, layers.entry_blocks(body_id), TextureLayers.ENTRY_KEYS
            )
        blocks: dict[str, object] = {}
        if data.get("map_texture_available"):
            blocks.update(layers.map_blocks(body_id))
        disp_meta = layers.displacement.get(body_id)
        if disp_meta is not None:
            blocks["displacement"] = displacement_block(disp_meta)
        return _restate(
            data, blocks, ("texture", "alternates", "layers", "displacement")
        )

    return patch_global_bundles(out_dir, patch)


def export_systems_only(engine) -> None:
    """`space-map-export --only systems` — rewrites systems/*.json,
    surface-maps.json and the blocks of the object bundles that mirror them.

    These files restate what the texture, ring and overlay bundles already say
    about themselves, so a credit or rights edit in the manifests, or a new
    tile pyramid, reaches the frontend without re-running the whole export.
    The planet records of the extrasolar export are not restated here.
    """
    out_dir = EXPORT_DIR / "v1"
    layers = TextureLayers.load(out_dir)
    # These two read this module through the objects package.
    from space_map_data.export.objects.body_radius import load_body_radii
    from space_map_data.export.sitemap import planet_page_names

    radius_table = load_radii(DOWNLOAD_DIR)
    entities = WikidataEntityCache()
    with Session(engine) as session:
        write_system_metadata(
            session,
            out_dir,
            load_orientation(DOWNLOAD_DIR),
            load_body_radii(
                session,
                radius_table.radii,
                radius_table.kernels,
                entities,
                UnitConverter(entities),
            ),
            load_nut_prec(DOWNLOAD_DIR),
            layers,
            load_ring_metadata(out_dir),
            planet_page_names(layers.planet_hosts()),
        )
        write_systems_global(
            out_dir,
            load_gms(DOWNLOAD_DIR).gms,
            load_nut_prec_angles(DOWNLOAD_DIR),
            load_nut_prec_phase_degrees(DOWNLOAD_DIR),
        )
    rewritten = patch_object_bundles(out_dir, layers)
    if rewritten:
        refresh_versions(out_dir, "objects")
    logger.info("Restated texture blocks on %d object bundle files", rewritten)
