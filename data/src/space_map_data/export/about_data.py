"""`v1/about-data.json` for the `/about/data` page.

One row for each kind of object, each map, each ring bundle and each 3D model:
how fine it is, and how many files and bytes it takes. A patch of a tile
pyramid is a row of its own. The shapes that come from light curves are one
row together. The figures of a map, a ring or a model come from the metadata
that ingest writes for its bundle, so there is no pass over the tiles or the
meshes. The objects are measured from their files, see `about_objects`. The
raw downloads are measured with a walk of their tree.
"""

import contextlib
import logging
import math
import os
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from queue import SimpleQueue

import orjson
from PIL import Image
from sqlalchemy.orm import Session

from space_map_data.constants.atmosphere.facts import ATMOSPHERE_FACTS
from space_map_data.export.about_objects import object_rows
from space_map_data.export.names import Names, ObjectNames, by_language
from space_map_data.export.objects.stars import PLANET_ID
from space_map_data.export.system_groups import (
    load_system_lookup,
    resolve_system_id,
)
from space_map_data.export.systems import (
    TextureLayers,
    layer_identity,
    load_model_metadata,
    load_radii,
    load_ring_metadata,
    ring_block,
)
from space_map_data.export.wikidata import WikidataEntityCache
from space_map_data.ingest.providers.models.config import MODEL_CATALOGS
from space_map_data.ingest.providers.textures.tiles import HEIGHT_LEVELS
from space_map_data.models.object import Object
from space_map_data.utils.paths import (
    DOWNLOAD_DIR,
    EXPORT_DIR,
    SOURCES_DIR,
    TILES_DIR,
)

logger = logging.getLogger(__name__)

# Values a whole-globe height image can hold: it has 8 bits.
_TIER_HEIGHT_LEVELS = 255

# Threads of `tree_bytes`.
_WALK_THREADS = 16

# The files of a model, low before high.
_MODEL_TIERS = ("low", "high")

# Kinds of craft model in the order of the page. Other kinds follow by name.
_CRAFT_KINDS = (
    "probe",
    "earth_sat",
    "station",
    "lander",
    "robot",
    "rocket",
    "generic_sat",
    "comparable",
)


def _figures(value: float, digits: int = 4) -> float:
    """``value`` to ``digits`` significant figures."""
    return float(f"{value:.{digits}g}")


def _dir_bytes(path: str) -> tuple[int, list[str]]:
    """Bytes of the files in ``path``, and its directories. A download that runs
    beside the export can take away either during the walk."""
    total = 0
    dirs = []
    with contextlib.suppress(FileNotFoundError), os.scandir(path) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                dirs.append(entry.path)
            elif entry.is_file(follow_symlinks=False):
                with contextlib.suppress(FileNotFoundError):
                    total += entry.stat(follow_symlinks=False).st_size
    return total, dirs


def tree_bytes(root: Path) -> int:
    """Bytes of the files below ``root``. A link is not a file of the tree.
    Directories are read in threads: on the NAS mount each is a round trip.
    A source can have hundreds of thousands of them, so the cost of a step must
    not grow with the number that waits."""
    total = 0
    pending = 0
    dirs = [str(root.resolve(strict=True))]
    done: SimpleQueue[Future[tuple[int, list[str]]]] = SimpleQueue()
    with ThreadPoolExecutor(_WALK_THREADS) as pool:
        while dirs or pending:
            for path in dirs:
                pool.submit(_dir_bytes, path).add_done_callback(done.put)
            pending += len(dirs) - 1
            size, dirs = done.get().result()
            total += size
    return total


def equator_radius_km(radii: dict) -> float:
    """Mean radius of the equator of a body, from its three semi-axes."""
    return (radii["a"] + radii["b"]) / 2


def ground_scale(width: int, radius_km: float | None) -> dict:
    """``m_per_px`` of a map that is ``width`` pixels around the equator.
    Empty for a body of unknown size."""
    if radius_km is None:
        return {}
    return {"m_per_px": _figures(2 * math.pi * radius_km * 1000 / width)}


def credit(meta: dict) -> dict:
    """Where a map or a patch comes from: the page of its source, who gives
    it, and the credit line. ``credits`` lists the works of a map of several."""
    fields = {"source": meta["source"], "organisation": meta["organisation"]}
    if meta.get("attribution") is not None:
        fields["attribution"] = meta["attribution"]
    if meta.get("credits"):
        fields["credits"] = [credit(work) for work in meta["credits"]]
    return fields


def tier_rows(meta: dict) -> list[dict]:
    """The whole-globe images of a bundle, coarsest first. A monthly map has
    one image for each frame, and their sizes add up."""
    exports = meta.get("exports") or {}
    frames = (
        list(exports.values()) if meta["type"] == "cylindrical_monthly" else [exports]
    )
    rows = [
        {
            "name": name,
            "width": image["width"],
            "height": image["height"],
            "size_bytes": sum(frame[name]["size_bytes"] for frame in frames),
        }
        for name, image in frames[0].items()
    ]
    return sorted(rows, key=lambda row: row["width"])


def cloud_tier_rows(bundle_dir: Path, meta: dict) -> list[dict]:
    """The images of a cloud overlay, coarsest first. Its metadata does not
    state their size, so the files tell it."""
    rows = []
    for name in meta["tiers"]:
        files = sorted(bundle_dir.glob(f"{name}_*.webp"))
        if not files:
            continue
        with Image.open(files[0]) as image:
            width, height = image.size
        rows.append(
            {
                "name": name,
                "width": width,
                "height": height,
                "size_bytes": sum(file.stat().st_size for file in files),
            }
        )
    return sorted(rows, key=lambda row: row["width"])


def _source_row(index: int, layer: dict, radius_km: float | None) -> dict:
    """One source of a pyramid. ``base`` covers the whole body, an ``inset``
    replaces it over a band, and ``detail`` gives a colour map its fine
    detail."""
    role = "detail" if layer.get("role") == "brightness" else "inset"
    row: dict = {
        "role": "base" if index == 0 else role,
        "width": layer["full_width"],
        **ground_scale(layer["full_width"], radius_km),
    }
    if layer.get("lat_range") is not None:
        row["lat_range"] = layer["lat_range"]
    return row


def patch_row(patch: dict, tile_size: int, radius_km: float | None) -> dict:
    """One patch: its sharpness, the ground it covers, its tiles."""
    grid_width = 2 * tile_size << patch["max_level"]
    bounds = patch["bounds"]
    row: dict = {
        "id": patch["id"],
        "name": patch["name"],
        "max_level": patch["max_level"],
        # The grid of a level can be finer than the mosaic.
        **ground_scale(min(grid_width, patch["full_width"]), radius_km),
        "lat": round((bounds["north"] + bounds["south"]) / 2, 4),
        "lon": round((bounds["east"] + bounds["west"]) / 2, 4),
        "tiles": sum(level["tiles"] for level in patch["levels"]),
        "size_bytes": sum(level["size_bytes"] for level in patch["levels"]),
        **credit(patch),
    }
    if radius_km is not None:
        per_degree = math.radians(radius_km)
        row["width_km"] = _figures(
            (bounds["east"] - bounds["west"])
            * per_degree
            * math.cos(math.radians(row["lat"]))
        )
        row["height_km"] = _figures((bounds["north"] - bounds["south"]) * per_degree)
    if standing := patch.get("structures"):
        row["structures"] = {
            "tiles": standing["tiles"],
            "size_bytes": standing["size_bytes"],
            "credits": [credit(work) for work in standing["credits"]],
        }
    return row


def pyramid_block(tiles: dict, radius_km: float | None) -> dict:
    """The tile pyramid of a map, from its descriptor."""
    width = 2 * tiles["tile_size"] << tiles["max_level"]
    levels = [*tiles["levels"], *tiles["cap_levels"]]
    # The alpha mask is a map of its own, listed with its layer.
    layers = [layer for layer in tiles["layers"] if layer.get("role") != "alpha"]
    finest = max(layer["full_width"] for layer in layers)
    block: dict = {
        "max_level": tiles["max_level"],
        "width": width,
        "height": width // 2,
        # A level can be wider than the finest source, which then sets the scale.
        **ground_scale(min(width, finest), radius_km),
        "tiles": sum(level["tiles"] for level in levels),
        "size_bytes": sum(level["size_bytes"] for level in levels),
        "sources": [
            _source_row(index, layer, radius_km) for index, layer in enumerate(layers)
        ],
    }
    if "displacement_scale_km" in tiles:
        block["height_step_m"] = _figures(
            tiles["displacement_scale_km"] * 1000 / HEIGHT_LEVELS
        )
    for key in ("height_accuracy_m", "height_accuracy_nearby_m"):
        if tiles.get(key) is not None:
            block[key] = tiles[key]
    if tiles.get("patches"):
        block["patches"] = [
            patch_row(patch, tiles["tile_size"], radius_km)
            for patch in tiles["patches"]
        ]
    return block


def map_row(
    layer: str,
    meta: dict,
    tiers: list[dict],
    radius_km: float | None,
    *,
    alternate: bool = False,
) -> dict:
    """One map of a world: its whole-globe images, and its pyramid if it has
    one. The credit and the frames are those of the pyramid, which can have
    another source than the images."""
    shown = meta.get("tiles") or meta
    row: dict = {
        "id": meta["id"],
        "layer": layer,
        **credit(shown),
    }
    if alternate:
        row["alternate"] = True
    if layer == "surface" and (instrument := layer_identity(meta)):
        row["instrument"] = instrument
    frames = shown.get("frames", meta.get("frames"))
    count = len(frames) if isinstance(frames, list) else frames
    if count and count > 1:
        row["frames"] = count
    row["tiers"] = [
        {**tier, **ground_scale(tier["width"], radius_km)} for tier in tiers
    ]
    if "displacement_scale_km" in meta:
        row["height_step_m"] = _figures(
            meta["displacement_scale_km"] * 1000 / _TIER_HEIGHT_LEVELS
        )
    if meta.get("tiles") is not None:
        row["tiles"] = pyramid_block(meta["tiles"], radius_km)
    return row


def has_no_surface(body_id: str) -> bool:
    """True for a giant planet: its surface map shows its cloud top."""
    facts = ATMOSPHERE_FACTS.get(body_id)
    return facts is not None and facts.note == "no_surface"


# The layers that hold a list of maps for each body.
_LISTED = ("alternates", "instruments")


def real_maps(layers: TextureLayers) -> TextureLayers:
    """``layers`` without the artist's impressions: the page counts only the
    worlds that a map of real images covers."""

    def real(name: str, metas: dict) -> dict:
        if name in _LISTED:
            return {
                body_id: kept
                for body_id, found in metas.items()
                if (kept := [m for m in found if not m.get("artist_impression")])
            }
        return {k: m for k, m in metas.items() if not m.get("artist_impression")}

    kept = layers.map(real)
    dropped = set(layers.textures) - set(kept.textures)
    if dropped:
        logger.info("About data: %d artist's impressions left out", len(dropped))
    return kept


# The kind of a layer's map rows, where it is not the layer's name.
_ROW_KINDS = {
    "textures": "surface",
    "alternates": "surface",
    "instruments": "surface",
    "displacement": "topography",
}


def world_maps(
    body_id: str, radius_km: float | None, out_dir: Path, layers: TextureLayers
) -> list[dict]:
    """The maps of one world, in the layer order of the credits page."""
    rows = []
    for layer, metas in layers.items():
        if (found := metas.get(body_id)) is None:
            continue
        kind = _ROW_KINDS.get(layer, layer)
        if layer in _LISTED:
            rows.extend(
                map_row(
                    kind,
                    meta,
                    tier_rows(meta),
                    radius_km,
                    alternate=layer == "alternates",
                )
                for meta in found
            )
        elif layer == "clouds":
            tiers = cloud_tier_rows(out_dir / "textures" / found["id"], found)
            # Each snapshot is a pyramid of its own, with no figures of a map's.
            rows.append(map_row(kind, {**found, "tiles": None}, tiers, radius_km))
        else:
            rows.append(map_row(kind, found, tier_rows(found), radius_km))
    return rows


def ring_row(meta: dict) -> dict:
    """One ring bundle: its radial range, its samples and its strip. The
    figures are those of the system files."""
    block = ring_block(meta)
    inner = block["inner_radius_km"]
    outer = block["outer_radius_km"]
    samples = block["sample_count"]
    return {
        "id": block["bundle"],
        "inner_radius_km": inner,
        "outer_radius_km": outer,
        "samples": samples,
        # The first and the last sample are on the two edges.
        "km_per_sample": _figures((outer - inner) / (samples - 1)),
        "size_bytes": meta["strip"]["size_bytes"],
        "sources": [
            {
                "source": source["source"],
                "organisation": source["organisation"],
                "attribution": source["work"],
            }
            for source in meta["sources"]
        ],
    }


def model_tiers(meta: dict) -> list[dict]:
    """The files of a model, low before high."""
    exports = meta["exports"]
    return [
        {
            "name": name,
            "triangles": exports[name]["stats"]["triangles"],
            "size_bytes": exports[name]["size_bytes"],
        }
        for name in _MODEL_TIERS
        if name in exports
    ]


def _model_credit(credit: dict, attribution: str | None = None) -> dict:
    """The credit of a model in the fields of a map credit. A model can have
    no source page."""
    fields = {"organisation": credit["name"]}
    if credit.get("url") is not None:
        fields["source"] = credit["url"]
    if attribution is not None:
        fields["attribution"] = attribution
    return fields


def craft_sources(meta: dict) -> list[dict]:
    """Who made the files of a model, the high file first. One author has one
    entry, with the page of the highest file."""
    sources: dict[str, dict] = {}
    for name in reversed(_MODEL_TIERS):
        tier = meta["exports"].get(name)
        if tier is not None:
            sources.setdefault(tier["credit"]["name"], _model_credit(tier["credit"]))
    return list(sources.values())


def shape_row(meta: dict) -> dict:
    """The shape model of a world. Its credit line is the citation of the
    data set."""
    return {
        "slug": meta["slug"],
        "provenance": meta["provenance"],
        "tiers": model_tiers(meta),
        "extent_m": _figures(meta["true_scale"]["max_extent_km"] * 1000),
        "sources": [_model_credit(meta["credit"], meta.get("citation"))],
    }


def craft_row(meta: dict, objects: list[tuple[str, str]]) -> dict:
    """One model of a craft or of another object. ``objects`` are the ids and
    English names of the objects that the map draws with it."""
    row: dict = {"slug": meta["slug"], "tiers": model_tiers(meta)}
    if (extent := meta["exports"]["high"].get("scale_meters")) is not None:
        row["extent_m"] = extent
    row["sources"] = craft_sources(meta)
    row["objects"] = len(objects)
    if len(objects) == 1:
        row["object"] = {"id": objects[0][0], "name": objects[0][1]}
    return row


def lightcurve_block(metas: list[dict]) -> dict:
    """The shapes from light curves, as one row. Their credit is that of their
    catalogues."""
    tiers = [tier for meta in metas for tier in meta["exports"].values()]
    catalogs = dict.fromkeys(tier["catalog"] for tier in tiers)
    return {
        "models": len(metas),
        "worlds": len({meta["object_id"] for meta in metas}),
        "triangles": sum(model_tiers(meta)[-1]["triangles"] for meta in metas),
        "size_bytes": sum(tier["size_bytes"] for tier in tiers),
        "sources": [
            {
                "source": MODEL_CATALOGS[name]["url"],
                "organisation": MODEL_CATALOGS[name]["default_attribution"],
            }
            for name in catalogs
        ],
    }


def craft_groups(
    session: Session, metas: list[dict], named: dict[str, Names], names: ObjectNames
) -> list[dict]:
    """The models that are not shapes of worlds, by kind. A model lists the
    objects whose ``model_name`` is its slug. Adds their names to ``named``."""
    slugs = [meta["slug"] for meta in metas]
    rows = session.query(Object.id, Object.model_name).filter(
        Object.model_name.in_(slugs)
    )
    by_slug = {object_id: slug for object_id, slug in rows}
    found = names.objects(by_slug)
    drawn: dict[str, list[tuple[str, str]]] = {}
    for object_id, slug in by_slug.items():
        drawn.setdefault(slug, []).append((object_id, found[object_id].name))

    by_kind: dict[str, list[dict]] = {}
    for meta in sorted(metas, key=lambda meta: meta["slug"]):
        objects = sorted(drawn.get(meta["slug"], []))
        if len(objects) == 1:
            named[objects[0][0]] = found[objects[0][0]]
        by_kind.setdefault(meta["kind"], []).append(craft_row(meta, objects))
    kinds = sorted(
        by_kind,
        key=lambda kind: (
            _CRAFT_KINDS.index(kind) if kind in _CRAFT_KINDS else len(_CRAFT_KINDS),
            kind,
        ),
    )
    return [{"kind": kind, "models": by_kind[kind]} for kind in kinds]


def _world_order(obj: Object, name: str) -> tuple:
    """The primary of a system first, then its moons in the order of their
    numbers. Bodies with no number go by name."""
    naif = obj.naif_id
    primary = naif is not None and naif % 100 == 99 and naif < 1000
    return (not primary, naif is None, naif or 0, name.lower())


def _placed(
    session: Session,
    body_ids: set[str],
    lookup: tuple,
    named: dict[str, Names],
    names: ObjectNames,
) -> list[tuple[Object, str | None]]:
    """The objects of ``body_ids`` in the order of the page, each with the id
    of its system: Mercury to Pluto, then the bodies that belong to none. Adds
    their names to ``named``."""
    bary_by_id, child_to_bary, _, system_order = lookup
    objects = session.query(Object).filter(Object.id.in_(body_ids)).all()
    for body_id in sorted(body_ids - {obj.id for obj in objects}):
        logger.warning("Metadata for %s has no matching Object row", body_id)
    named.update((obj.id, names.of(obj)) for obj in objects)
    placed = [
        (obj, resolve_system_id(obj, bary_by_id, child_to_bary)) for obj in objects
    ]
    return sorted(
        placed,
        key=lambda item: (
            item[1] is None,
            system_order.get(item[1], 0),
            _world_order(item[0], named[item[0].id].name),
        ),
    )


def _world_rows(
    placed: list[tuple[Object, str | None]],
    field: str,
    rows: dict[str, list[dict]],
    named: dict[str, Names],
) -> list[dict]:
    """The worlds that have ``rows``, in the order of the page."""
    return [
        {"id": obj.id, "name": named[obj.id].name, field: rows[obj.id]}
        for obj, _ in placed
        if obj.id in rows
    ]


def build_about_data(
    session: Session,
    names: ObjectNames,
    out_dir: Path,
    radii: dict[int, dict],
    layers: TextureLayers,
    rings: dict[str, list[dict]],
    models: dict[str, dict],
    extrasolar_dir: Path,
    sources_dir: Path,
) -> dict:
    """The payload. The objects are one row for each kind, with the
    extrasolar export below `extrasolar_dir`. `sources_dir` holds the raw
    downloads.
    The maps are grouped by planetary system. The rings and the shape models
    are lists of worlds in the same order. The rows have the English names of
    the pages (`export.names`), and `names` holds the other languages.
    An artist's impression is no map of the world (`real_maps`), and an
    exoplanet has no Object row."""
    layers = real_maps(layers)
    mapped = {b for b in layers.body_ids() if not PLANET_ID.match(b)}
    lightcurve = []
    craft = []
    shapes: dict[str, list[dict]] = {}
    for _, meta in sorted(models.items()):
        if meta["kind"] != "shape_model":
            craft.append(meta)
        elif meta["provenance"] == "lightcurve":
            lightcurve.append(meta)
        else:
            shapes.setdefault(meta["object_id"], []).append(shape_row(meta))

    lookup = load_system_lookup(session, names)
    _, _, system_names, system_order = lookup
    named: dict[str, Names] = {}
    placed = _placed(session, mapped | set(rings) | set(shapes), lookup, named, names)

    grouped: dict[str | None, list[dict]] = {}
    for obj, system_id in placed:
        if obj.id not in mapped:
            continue
        triaxial = radii.get(obj.naif_id) if obj.naif_id is not None else None
        radius_km = equator_radius_km(triaxial) if triaxial else None
        if radius_km is None:
            logger.warning("No radius for %s: its maps get no ground scale", obj.id)
        world: dict = {"id": obj.id, "name": named[obj.id].name}
        if radius_km is not None:
            world["radius_km"] = _figures(radius_km, 6)
        if has_no_surface(obj.id):
            world["no_surface"] = True
        world["maps"] = world_maps(obj.id, radius_km, out_dir, layers)
        grouped.setdefault(system_id, []).append(world)

    named.update((sys_id, system_names[sys_id]) for sys_id in grouped if sys_id)
    systems: list[dict] = [
        {
            "id": sys_id,
            "name": system_names[sys_id].name,
            # The planet the system takes its name from: naif-X99 for naif-X.
            "primary_id": f"naif-{system_order[sys_id] * 100 + 99}",
            "worlds": worlds,
        }
        for sys_id, worlds in grouped.items()
        if sys_id is not None
    ]
    if None in grouped:
        systems.append({"id": None, "name": None, "worlds": grouped[None]})

    model_block: dict = {
        "worlds": _world_rows(placed, "models", shapes, named),
        "craft": craft_groups(session, craft, named, names),
    }
    if lightcurve:
        model_block["lightcurve"] = lightcurve_block(lightcurve)
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        # The bodies with a map, a ring or a shape model. Shapes from light
        # curves do not count: the models figure already holds them.
        "worlds": len(placed),
        "download_bytes": tree_bytes(sources_dir),
        "objects": object_rows(out_dir, extrasolar_dir),
        "systems": systems,
        "rings": _world_rows(
            placed,
            "rings",
            {
                body_id: [ring_row(meta) for meta in metas]
                for body_id, metas in rings.items()
            },
            named,
        ),
        "models": model_block,
        "names": by_language(named),
    }


def write_about_data(
    session: Session,
    names: ObjectNames,
    out_dir: Path,
    radii: dict[int, dict],
    layers: TextureLayers,
    rings: dict[str, list[dict]],
    models: dict[str, dict],
) -> None:
    """Emit `v1/about-data.json`."""
    t0 = time.monotonic()
    payload = build_about_data(
        session,
        names,
        out_dir,
        radii,
        layers,
        rings,
        models,
        TILES_DIR,
        SOURCES_DIR,
    )
    (out_dir / "about-data.json").write_bytes(
        orjson.dumps(payload, option=orjson.OPT_INDENT_2)
    )
    worlds = [world for system in payload["systems"] for world in system["worlds"]]
    maps = [row for world in worlds for row in world["maps"]]
    model_block = payload["models"]
    logger.info(
        "Wrote about-data.json (%d objects in %d kinds, %d worlds, %d maps, "
        "%d with tiles, %d patches, %d ring bundles, %d shape models, "
        "%d from light curves, %d other models, %d bytes of downloads) in %.1fs",
        sum(row["count"] for row in payload["objects"] if "part_of" not in row),
        len(payload["objects"]),
        payload["worlds"],
        len(maps),
        sum(1 for row in maps if "tiles" in row),
        sum(len(row["tiles"].get("patches", [])) for row in maps if "tiles" in row),
        sum(len(world["rings"]) for world in payload["rings"]),
        sum(len(world["models"]) for world in model_block["worlds"]),
        model_block.get("lightcurve", {}).get("models", 0),
        sum(len(group["models"]) for group in model_block["craft"]),
        payload["download_bytes"],
        time.monotonic() - t0,
    )


def export_about_data_only(engine) -> None:
    """`space-map-export --only about-data`. It writes that one file."""
    out_dir = EXPORT_DIR / "v1"
    with Session(engine) as session:
        write_about_data(
            session,
            ObjectNames(WikidataEntityCache(), session),
            out_dir,
            load_radii(DOWNLOAD_DIR).radii,
            TextureLayers.load(out_dir),
            load_ring_metadata(out_dir),
            load_model_metadata(out_dir),
        )
