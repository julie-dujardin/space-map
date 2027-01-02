"""Build object detail dicts and write them as hash-bucketed JSON files.

Objects are grouped by `hash(id) % N`, N picked per tier so bundles compress to
~200 KiB — large enough to keep file count down, small enough for the
Cloudflare Workers Assets upload API's gateway timeout. Bundle files live at:

  objects/__global__/{bucket}.json.gz
  objects/{lang}/{bucket}.json.gz

N is published in `metadata.json` under `object_bundles` so the frontend can
reconstruct a bundle URL from an id alone (needed for deep links).
"""

import gzip
import hashlib
import logging
import math
from collections.abc import Mapping
from pathlib import Path

import orjson

from space_map_data.constants.earth_sats.launch_vehicles import (
    LAUNCH_VEHICLE_SLUG_PREFIX,
    match_launch_vehicle_slug,
)
from space_map_data.constants.planets.families import (
    NOMINAL_SOLAR_VALUES,
    SUN_LUMINOSITY_W,
)
from space_map_data.constants.providers import LANGUAGES
from space_map_data.constants.stars import families as star_rules
from space_map_data.export.disk_photometry import lunar_weight_scale
from space_map_data.export.ephemeris import (
    ephemeris_accuracy_for,
    ephemeris_archive_for,
)
from space_map_data.export.images import collect_object_images
from space_map_data.export.names import (
    Names,
    ObjectNames,
    overrides_in,
    resolve_wikidata_qid,
)
from space_map_data.export.objects import body_density, body_mass
from space_map_data.export.objects.activity import activity_block
from space_map_data.export.objects.ages import ages_block
from space_map_data.export.objects.atmosphere import atmosphere_block
from space_map_data.export.objects.body_mass import BodyMasses
from space_map_data.export.objects.body_radius import (
    BodyRadii,
    BodyRadius,
    bundle_fields,
)
from space_map_data.export.objects.celestrak import (
    build_satcat_global,
    build_satcat_localized,
    covered_authoritative_qids,
    merge_operator_qids,
    satcat_describes,
)
from space_map_data.export.objects.compact import CompactMap
from space_map_data.export.objects.interior import interior_block
from space_map_data.export.objects.moon_sources import MoonSourceBlocks
from space_map_data.export.objects.pick import pick_attrs
from space_map_data.export.objects.radiation import radiation_block
from space_map_data.export.objects.rings import (
    RingMoon,
    ring_feature_localized,
    ring_features_block,
    ring_images_block,
    ring_sources_block,
    ring_stats_block,
    ring_system_localized,
)
from space_map_data.export.objects.sbdb import build_sbdb
from space_map_data.export.objects.temperature import (
    heliocentric_distance_au,
    temperature_block,
)
from space_map_data.export.objects.topic_pages import (
    atmosphere_page_localized,
    exploration_page_localized,
    interior_page_localized,
)
from space_map_data.export.objects.wikidata_claims import (
    ENTITY_REF_CLAIMS,
    GLOBAL_CLAIMS,
    attach_country_group_link,
    attach_ground_place_link,
    attach_launch_vehicle_group_link,
    drop_covered_qids,
    extract_claims,
    launchlog_vehicle_ref,
    mpc_site_ref,
    resolve_entity_ref,
    resolve_unit,
)
from space_map_data.export.objects.wikipedia import (
    WikipediaSummary,
    load_wikipedia_summaries_for_qid,
)
from space_map_data.export.panoramas import panoramas_block
from space_map_data.export.position.frames import MOON_ORBIT_ATTR, moon_orbit_cached
from space_map_data.export.quantities import UnitConverter
from space_map_data.export.small_body_color import resolve_major_body_color
from space_map_data.export.systems import (
    TextureLayers,
    clouds_block,
    displacement_block,
    ring_block,
)
from space_map_data.export.wikidata import (
    WikidataEntity,
    WikidataEntityCache,
    active_statements,
)
from space_map_data.extrasolar.families import most_specific, of_spectral_type
from space_map_data.models.object import (
    Launchlog,
    ModelProvenance,
    Object,
    ObjectType,
    OrbitalSource,
)
from space_map_data.models.object.sbdb import OrbitClass
from space_map_data.utils.designations import is_iau_named

logger = logging.getLogger(__name__)

# Target average members per bundle. N = ceil(total / K) is picked at export
# time so per-bundle size stays constant as the DB grows. Frontend reads N
# back from metadata.json to compute bucket ids via `hash(id) % N`.
K_GLOBAL = 1100
K_LOCALIZED = 5500

_QID_CURRENCY = "Q8142"

SUN_LUMINOSITY_REFERENCE = {**NOMINAL_SOLAR_VALUES, "note": "nominal solar luminosity"}


def hash_bucket(obj_id: str, n_buckets: int) -> int:
    """Deterministic bucket from object id. Must mirror the frontend impl.

    First 4 bytes of sha256(id) as a big-endian uint32, mod n_buckets — sha256
    is overkill but makes the JS port trivial via SubtleCrypto.
    """
    return (
        int.from_bytes(hashlib.sha256(obj_id.encode()).digest()[:4], "big") % n_buckets
    )


def _iso_currency_code(
    unit_qid: str, wikidata_entities: WikidataEntityCache
) -> str | None:
    """Return the ISO 4217 code if *unit_qid* is a currency, else None."""
    entity = wikidata_entities.get_referenced(unit_qid)
    if not entity:
        return None
    p31_qids = {
        stmt.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("id")
        for stmt in active_statements(entity["claims"], "P31")
    }
    if _QID_CURRENCY not in p31_qids:
        return None
    for stmt in active_statements(entity["claims"], "P498"):
        dv = stmt.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(dv, str):
            return dv
    return None


_CROSS_REF_FIELDS = (
    "wikidata_qid",
    "naif_id",
    "spkid",
    "mpc_designation",
    "norad_cat_id",
    "cospar_id",
)

_ORBIT_FIELDS = ("epoch_jd", "a", "e", "i", "om", "w", "ma", "n")
_SGP4_CELESTRAK_FIELDS = (
    "BSTAR",
    "MEAN_MOTION_DOT",
    "MEAN_MOTION_DDOT",
    "ELEMENT_SET_NO",
    "REV_AT_EPOCH",
)
# Gate on parent_id rather than reading `obj.celestrak` directly, to avoid a
# cross-thread lazy load for non-earth-orbiting spacecraft.
_EARTH_OBJECT_ID = "naif-399"


def _orbit_elements(obj: Object, attrs: tuple[str, ...]) -> dict:
    """Pick unified-name kepler elements from the right sub-table by ``orbital_source``.

    Small-body moons go through ``moon_orbit``, which matches the position
    writer's units and frame. Earth sats hold no elements of their own — the
    snapshot overlay attaches the week's set as ``_daily_kepler``, the same
    dict the elements writer reads.
    """
    src = obj.orbital_source
    if src in (OrbitalSource.celestrak, OrbitalSource.spacetrack):
        daily = getattr(obj, "_daily_kepler", None)
        if daily is None:
            return {}
        return {a: daily[a] for a in attrs if daily.get(a) is not None}
    if src == OrbitalSource.sbdb:
        return pick_attrs(obj.sbdb, attrs) if obj.sbdb is not None else {}
    if src in MOON_ORBIT_ATTR:
        elements = moon_orbit_cached(obj, src)
        return {a: elements[a] for a in attrs if a in elements}
    if src == OrbitalSource.spice:
        return pick_attrs(obj.horizons, attrs) if obj.horizons is not None else {}
    return {}


class ChunkObjectData:
    """Per-object JSON dicts built for one chunk, ready to be bundled.

    `localized_data[lang][obj_id]` is absent when the frontend should skip
    that fetch. `has_localized[obj_id]` gates it on a single bit, also shipped
    per-row in the binary chunk.
    """

    __slots__ = ("global_data", "has_localized", "localized_data")

    def __init__(self):
        self.global_data: CompactMap = CompactMap()
        self.localized_data: dict[str, CompactMap] = {
            lang: CompactMap() for lang in LANGUAGES
        }
        self.has_localized: dict[str, bool] = {}


def build_chunk_object_data(
    objects: list[Object],
    names: ObjectNames,
    wikidata_entities: WikidataEntityCache,
    chunk_entities: dict[str, WikidataEntity | None],
    units: UnitConverter,
    nasa_science_urls: dict[str, str],
    orientation: dict[int, dict],
    body_radii: BodyRadii,
    body_masses: BodyMasses,
    gms: dict[int, float],
    nut_prec: dict[int, dict[str, list[float]]],
    layers: TextureLayers,
    model_sources: dict[str, dict],
    probe_kernel_sources: dict[int, str | None],
    probe_ephemeris_accuracy: dict[int, float],
    probe_position_sources: dict[int, list[dict]],
    nomenclature_body_ids: set[str],
    parent_names: Mapping[str, Names],
    page_links: Mapping[str, Mapping[str, Names]],
    taxonomy: dict,
    ring_moons: Mapping[str, RingMoon],
    ring_metadata: dict[str, list[dict]],
    moon_sources: MoonSourceBlocks,
    planet_fields: dict[str, dict],
) -> ChunkObjectData:
    """Build per-object global and localized JSON dicts (no I/O)."""
    out = ChunkObjectData()

    for obj in objects:
        qid = resolve_wikidata_qid(obj)
        wd = chunk_entities.get(qid) if qid else None
        try:
            extracted = (
                extract_claims(
                    wd["claims"], qid=qid, wikidata_entities=wikidata_entities
                )
                if qid and wd
                else {}
            )
        except Exception as exc:
            logger.error("Error extracting claims for %s (%s): %s", obj.id, qid, exc)
            extracted = {}

        # A launch sibling's row says nothing about who operates this
        # craft, and must not suppress its own Wikidata claims.
        sat = obj.satcat if satcat_describes(obj) else None
        drop_covered_qids(extracted, covered_authoritative_qids(sat), obj.id)
        merge_operator_qids(extracted, sat)

        obj_names = names.of(obj, wd)
        parent = (
            parent_names.get(obj.parent_id)
            if obj.object_type == ObjectType.moon and obj.parent_id is not None
            else None
        )
        links = page_links.get(obj.id, {})
        out.global_data[obj.id] = _build_global(
            obj,
            obj_names,
            parent,
            extracted,
            wikidata_entities,
            units,
            nasa_science_urls,
            orientation,
            body_radii,
            body_masses,
            gms,
            nut_prec,
            layers,
            model_sources,
            probe_kernel_sources,
            probe_ephemeris_accuracy,
            probe_position_sources,
            nomenclature_body_ids,
            taxonomy,
            ring_moons,
            ring_metadata,
            moon_sources,
            planet_fields,
        )

        wiki_summaries = load_wikipedia_summaries_for_qid(qid) if qid else {}

        any_localized = False
        for lang in LANGUAGES:
            wiki_summary = wiki_summaries.get(lang)
            lang_data = _build_localized(
                obj,
                obj_names,
                parent,
                links,
                lang,
                wikidata_entities,
                wd,
                extracted,
                wiki_summary,
            )
            if lang_data:
                out.localized_data[lang][obj.id] = lang_data
                any_localized = True
        out.has_localized[obj.id] = any_localized

    return out


def add_link_names(
    chunk: ChunkObjectData, obj_id: str, links: Mapping[str, Names]
) -> None:
    """Add the names of pages that ``obj_id`` links to, by page id, to its
    localized entries. A pass after the object data adds to the existing
    entries only, because the binary chunk holds the `has_localized` bit."""
    for lang in LANGUAGES:
        entry = chunk.localized_data[lang].get(obj_id)
        if entry is not None and (found := overrides_in(links, lang)):
            entry.setdefault("link_names", {}).update(found)


def write_object_bundles(
    out_dir: Path,
    global_data: Mapping[str, dict],
    localized_data: Mapping[str, Mapping[str, dict]],
) -> dict[str, int]:
    """Hash-bucket per-object dicts and write one gzipped JSON per bucket.

    Returns `{"global": N_global, lang: N_lang, ...}` for publication in
    metadata.json so the frontend can reproduce the bucket math from an id.
    A tier with zero entries gets N=0 and no directory.
    """
    bundle_ns: dict[str, int] = {}

    n_global = max(1, math.ceil(len(global_data) / K_GLOBAL)) if global_data else 0
    bundle_ns["global"] = n_global
    if n_global:
        _write_hashed_bundles(out_dir / "objects" / "__global__", global_data, n_global)

    for lang in LANGUAGES:
        by_id = localized_data.get(lang, {})
        n_lang = max(1, math.ceil(len(by_id) / K_LOCALIZED)) if by_id else 0
        bundle_ns[lang] = n_lang
        if n_lang:
            _write_hashed_bundles(out_dir / "objects" / lang, by_id, n_lang)

    logger.info(
        "Wrote object bundles: global N=%d (%d objects), langs: %s",
        n_global,
        len(global_data),
        ", ".join(
            f"{lang}={bundle_ns[lang]}({len(localized_data.get(lang, {}))})"
            for lang in LANGUAGES
        ),
    )
    return bundle_ns


def _write_hashed_bundles(
    dir_path: Path, by_id: Mapping[str, dict], n_buckets: int
) -> None:
    """Write one gzipped JSON object for each bucket of `hash(id) % n_buckets`.

    It builds one bucket at a time, and the entries stay JSON bytes.
    The catalogue is too large to hold whole as dicts or as one JSON.
    """
    raw = (
        by_id.raw
        if isinstance(by_id, CompactMap)
        else lambda obj_id: orjson.dumps(by_id[obj_id])
    )
    ids_by_bucket: dict[int, list[str]] = {}
    for obj_id in by_id:
        ids_by_bucket.setdefault(hash_bucket(obj_id, n_buckets), []).append(obj_id)
    dir_path.mkdir(parents=True, exist_ok=True)
    for bucket, ids in ids_by_bucket.items():
        entries = b",".join(orjson.dumps(i) + b":" + raw(i) for i in ids)
        (dir_path / f"{bucket}.json.gz").write_bytes(
            gzip.compress(b"{" + entries + b"}")
        )


_IMAGE_KEYS = {"image", "logo_image"}

# Readings inside a `temperatures` entry, normalized to canonical kelvin so
# every body plots on one scale regardless of the source unit.
_TEMPERATURE_READINGS = ("min", "mean", "max")


def render_quality(obj: Object, size: BodyRadius | None) -> str | None:
    """Best-available-asset render tier for an object.

    high: a faithful 3D model, a map texture, or the procedural star surface.
    medium: an approximate 3D model.
    low: a size only, the sphere or ellipsoid of the `body_radius` pick.
    None: no known physical extent. The body draws as a halo or a point.
    """
    has_model = obj.model_name is not None
    if has_model and obj.model_provenance not in {
        ModelProvenance.lightcurve,
        ModelProvenance.reconstruction,
    }:
        return "high"
    if obj.map_texture_available:
        return "high"
    # Stars ship no texture asset — the frontend's star-surface shader is a
    # faithful surface, not a size-only sphere.
    if obj.object_type == ObjectType.star:
        return "high"
    if has_model:
        return "medium"
    return "low" if size is not None else None


def build_model_sources(
    model_metadata: dict[str, dict],
    probe_names: Mapping[int, Names],
) -> dict[str, dict]:
    """Map shape-model slug → compact provenance block for the detail drawer.

    Keyed by slug to match ``model_name``; spacecraft bundles are excluded —
    natural bodies only. ``probe_names`` names each probe of the registry.
    """
    out: dict[str, dict] = {}
    for slug, meta in model_metadata.items():
        if meta.get("kind") != "shape_model":
            continue
        block: dict = {"provenance": meta.get("provenance")}
        if meta.get("technique"):
            block["technique"] = meta["technique"]
        # Who derived the shape, when that isn't just the archive under another
        # name — DAMIT bundles credit the inversion's authors.
        author = (meta.get("credit") or {}).get("name")
        if author and author != meta.get("archive"):
            block["author"] = author
        if meta.get("archive"):
            block["archive"] = meta["archive"]
        if meta.get("archive_url"):
            block["archive_url"] = meta["archive_url"]
        probe_id = meta.get("probe_id")
        if probe_id is not None:
            craft = probe_names.get(int(probe_id))
            if craft is not None:
                block["mission"] = {
                    "name": craft.name,
                    "primary_type": "object",
                    "primary_id": f"probe-{int(probe_id)}",
                }
            else:
                logger.warning(
                    "model %s: probe_id %s absent from registry — no mission link",
                    slug,
                    probe_id,
                )
        out[slug] = block
    return out


def _wikidata_readings(
    extracted: dict, units: UnitConverter, obj_id: str
) -> list[dict]:
    """Flatten Wikidata's temperature claims to kelvin readings.

    Kelvin: a ratio scale, needed for the log segment used for stellar readings.
    """
    result = []
    for entry in extracted.get("temperatures", []):
        for reading in _TEMPERATURE_READINGS:
            val = entry.get(reading)
            if val is None:
                continue
            kelvin = units.convert_temperature(float(val["value"]), val["unit"])
            if kelvin is None:
                logger.warning(
                    "Dropping %s %s temperature on %s: unknown unit %s",
                    entry["part"],
                    reading,
                    obj_id,
                    val["unit"],
                )
                continue
            result.append(
                {
                    "part": entry["part"],
                    "kind": reading,
                    "k": kelvin["value"],
                }
            )
    return result


def _payload_launch(obj: Object) -> Launchlog | None:
    """The launch of a craft. A stage or a fragment shares the launchlog row of
    a payload, but is none. Reads the FK first, as `satcat_describes` does."""
    if obj.launchlog_jcat is None or obj.object_type != ObjectType.spacecraft:
        return None
    return obj.launchlog


def _build_global(
    obj: Object,
    names: Names,
    parent: Names | None,
    extracted: dict,
    wikidata_entities: WikidataEntityCache,
    units: UnitConverter,
    nasa_science_urls: dict[str, str],
    orientation: dict[int, dict],
    body_radii: BodyRadii,
    body_masses: BodyMasses,
    gms: dict[int, float],
    nut_prec: dict[int, dict[str, list[float]]],
    layers: TextureLayers,
    model_sources: dict[str, dict],
    probe_kernel_sources: dict[int, str | None],
    probe_ephemeris_accuracy: dict[int, float],
    probe_position_sources: dict[int, list[dict]],
    nomenclature_body_ids: set[str],
    taxonomy: dict,
    ring_moons: Mapping[str, RingMoon],
    ring_metadata: dict[str, list[dict]],
    moon_sources: MoonSourceBlocks,
    planet_fields: dict[str, dict],
) -> dict:
    """Build the language-independent JSON dict for an object."""
    data: dict = {
        "id": obj.id,
        "type": obj.object_type,
    }
    if obj.map_texture_available:
        data["map_texture_available"] = True
        if maps := layers.map_blocks(obj.id):
            data.update(maps)
        else:
            logger.warning(
                "Texture metadata missing for %s; skipping attribution", obj.id
            )
    if obj.model_name is not None:
        data["model_name"] = obj.model_name
        model_source = model_sources.get(obj.model_name)
        if model_source:
            data["model_source"] = model_source
    size = body_radii.of(obj)
    quality = render_quality(obj, size)
    if quality is not None:
        data["render_quality"] = quality
    clouds_meta = layers.clouds.get(obj.id)
    if clouds_meta is not None:
        data["clouds"] = clouds_block(clouds_meta)
    disp_meta = layers.displacement.get(obj.id)
    if disp_meta is not None:
        data["displacement"] = displacement_block(disp_meta)
    if obj.has_rings:
        data["has_rings"] = True
        # Also on the object, not just the system file: ringed small bodies have
        # no system file to carry them. Emitted for giants too, from the same
        # metadata, so the two copies can't disagree.
        metas = ring_metadata.get(obj.id)
        if metas:
            data["rings"] = [ring_block(m) for m in metas]
        else:
            logger.warning("Ring metadata missing for %s; skipping bundles", obj.id)
    if obj.id in nomenclature_body_ids:
        data["has_nomenclature"] = True
    data["name"] = names.name
    # Top level, so a moon with no position names its host too.
    if parent is not None:
        data["parent_name"] = parent.name
    # Surface colour of a moon, albedo of a planet or a moon. Small bodies
    # have their colour in `sbdb`.
    if obj.object_type in (ObjectType.planet, ObjectType.moon):
        surface = resolve_major_body_color(obj.naif_id)
        if surface.color is not None:
            data["color"] = surface.color
            data["color_method"] = surface.method
        if surface.geometric_albedo is not None:
            data["geometric_albedo"] = surface.geometric_albedo
    # The Sun's nominal luminosity, and its star families for its page's tiles.
    if obj.object_type == ObjectType.star:
        data["luminosity_w"] = SUN_LUMINOSITY_W
        data["luminosity_reference"] = SUN_LUMINOSITY_REFERENCE
        data["star_families"] = most_specific(
            of_spectral_type(star_rules.SUN_SPECTRAL_TYPE),
            star_rules.FAMILIES,
            star_rules.PARENTS,
        )
    data.update(planet_fields.get(obj.id, {}))
    # Factor on the lunar weight of the ground, where a disk-resolved fit is published.
    weight_scale = lunar_weight_scale(obj.id)
    if weight_scale is not None:
        data["lunar_weight_scale"] = weight_scale
    if obj.mpc_designation is not None:
        data["sbdb_primary_designation"] = obj.mpc_designation
    if obj.provisional_designation is not None:
        data["provisional_designation"] = obj.provisional_designation
    # The page name of a moon can be a Wikidata label, so it cannot tell.
    if obj.object_type == ObjectType.moon:
        data["iau_named"] = is_iau_named(obj.name, obj.provisional_designation)

    # Wikidata notability signal — search ranks "show all group members" by it.
    if obj.sitelinks_count:
        data["sitelinks_count"] = obj.sitelinks_count

    if obj.discovery_year is not None:
        data["discovery_year"] = obj.discovery_year

    # Cross-references
    cross_refs = pick_attrs(obj, _CROSS_REF_FIELDS)
    if cross_refs:
        data["cross_refs"] = cross_refs

    nasa_url = nasa_science_urls.get(obj.id)
    if nasa_url:
        data["nasa_science_url"] = nasa_url

    # Top-level rather than inside `orbit` so probes (which ship no Kepler
    # block) still carry their archive credit.
    archive = ephemeris_archive_for(obj, probe_kernel_sources)
    if archive is not None:
        data["ephemeris_source"] = archive
    # Present only where the trajectory was derived, so its absence means
    # tracked rather than unknown.
    accuracy_km = ephemeris_accuracy_for(obj, probe_ephemeris_accuracy)
    if accuracy_km is not None:
        data["ephemeris_accuracy_km"] = round(accuracy_km)
    # The works that place a craft on the ground, where a traverse does.
    if obj.probe_id in probe_position_sources:
        data["position_sources"] = probe_position_sources[obj.probe_id]

    # Orbital elements — parabolic comets use q/tp instead of a/ma/n
    sbdb = obj.sbdb if obj.spkid is not None else None
    if sbdb is not None and sbdb.class_ == OrbitClass.PAR:
        orbit = _orbit_elements(obj, ("epoch_jd", "e", "i", "om", "w"))
        if sbdb.q is not None:
            orbit["q"] = sbdb.q
        if sbdb.tp is not None:
            orbit["tp"] = sbdb.tp
    else:
        orbit = _orbit_elements(obj, _ORBIT_FIELDS)
    if orbit:
        orbit["scale"] = obj.scale
        if obj.parent_id is not None:
            orbit["parent_id"] = obj.parent_id
        if obj.orbital_source is not None:
            orbit["source"] = obj.orbital_source
        # SGP4 init fields for CelesTrak-sourced earth sats — the frontend uses
        # these to build a satellite.js satrec at load time, avoiding a Kepler
        # fallback while the element chunk is still in flight.
        if (
            obj.parent_id == _EARTH_OBJECT_ID
            and obj.norad_cat_id is not None
            and obj.celestrak is not None
        ):
            for attr in _SGP4_CELESTRAK_FIELDS:
                val = getattr(obj.celestrak, attr)
                if val is not None:
                    orbit[attr.lower()] = val
        data["orbit"] = orbit

    # Orientation data (from SPICE PCK)
    if obj.naif_id is not None and obj.naif_id in orientation:
        data["orientation"] = orientation[obj.naif_id]

    # Nutation/precession coefficients (paired with global nut_prec_angles.json)
    if obj.naif_id is not None and obj.naif_id in nut_prec:
        data["nut_prec"] = nut_prec[obj.naif_id]

    # The size, the mass and the density from them, each with its source.
    data.update(bundle_fields(size))
    mass = body_masses.of(obj)
    data.update(body_mass.bundle_fields(mass))
    density = body_density.density_of(obj, mass, size, body_masses, body_radii)
    data.update(body_density.bundle_fields(density))

    # Gravitational parameter (km^3/s^2) from SPICE PCK
    if obj.naif_id is not None and obj.naif_id in gms:
        data["gm"] = gms[obj.naif_id]

    # Cited atmospheric facts — only the two dozen bodies with a measured
    # envelope have one.
    atmosphere = atmosphere_block(obj.id)
    if atmosphere is not None:
        data["atmosphere"] = atmosphere

    # Cited interior facts: a layer model for the bodies a mission reached,
    # a spectral estimate for the asteroids that only have a class.
    interior = interior_block(obj.id, taxonomy)
    if interior is not None:
        data["interior"] = interior

    # What the interior is still doing about it — volcanism, tectonics, the
    # tide that supplies the heat, and the field a convecting core makes.
    activity = activity_block(obj.id)
    if activity is not None:
        data["activity"] = activity

    ages = ages_block(obj.naif_id)
    if ages is not None:
        data["ages"] = ages

    # How much ionizing radiation the place delivers: published where anyone
    # has measured or modelled one, and computed from the cosmic ray field
    # everywhere it can be — which is everywhere outside a magnetosphere.
    radiation = radiation_block(
        obj.id,
        parent_id=obj.parent_id,
        distance_au=heliocentric_distance_au(orbit.get("a"), obj.parent_id),
    )
    if radiation is not None:
        data["radiation"] = radiation

    # Named rings, gaps and ringlets: what the ring system *is*, next to the
    # render bundles in systems/{bary}.json that say what it looks like.
    ring_features = ring_features_block(obj.id, ring_moons)
    if ring_features:
        data["ring_features"] = ring_features
        data["ring_sources"] = ring_sources_block(obj.id)
        if ring_stats := ring_stats_block(obj.id):
            data["ring_stats"] = ring_stats
        if ring_images := ring_images_block(obj.id):
            data["ring_images"] = ring_images

    # Ground-level sphere textures placed on this body, in traverse order.
    panoramas = panoramas_block(obj.id)
    if panoramas:
        data["panoramas"] = panoramas

    # SBDB extras
    if sbdb is not None:
        sbdb_data = build_sbdb(sbdb, units)
        if sbdb_data:
            data["sbdb"] = sbdb_data
        if (found := obj.mpc_discovery) is not None:
            data["mpc_discovery"] = pick_attrs(found, ("date", "discoverers"))
            if found.site is not None:
                data["mpc_discovery"]["site"] = mpc_site_ref(
                    found.site, found.date
                ).to_dict()

    # Asteroid-moon providers, one block each: SBDB says a moon exists,
    # AsterSat says where it is, Johnston says what it is and who found it.
    data.update(moon_sources.get(obj.id, {}))

    # CelesTrak enrichment
    if obj.norad_cat_id is not None and obj.satcat is not None:
        celestrak_data = build_satcat_global(
            obj.satcat, units, own_craft=satcat_describes(obj)
        )
        if celestrak_data:
            data["celestrak"] = celestrak_data

    if (log := _payload_launch(obj)) is not None and (
        family := match_launch_vehicle_slug(log.lv_type)
    ):
        data["launch_vehicle"] = f"{LAUNCH_VEHICLE_SLUG_PREFIX}{family}"

    # Images: pre-selected at ingest time (best per derivative tree).
    images = collect_object_images(obj.id)
    if images:
        data["images"] = images

    # Wikidata claims (non-localized, excluding image fields handled above)
    if extracted:
        wikidata_section: dict = {}
        # The radius is in `radii`.
        # Body mass/density stay for the deployed frontend until it reads `mass_kg`.
        wikidata_keys = [c.key for c in GLOBAL_CLAIMS if c.key != "radius"]
        for key in wikidata_keys:
            if key in _IMAGE_KEYS:
                continue
            if key in extracted:
                val = extracted[key]
                if isinstance(val, dict) and "unit" in val:
                    iso = _iso_currency_code(val["unit"], wikidata_entities)
                    if iso:
                        val = {"value": val["value"], "currency": iso}
                    else:
                        converted = units.convert(float(val["value"]), val["unit"])
                        if converted is not None:
                            val = converted
                        else:
                            resolved = resolve_unit(val["unit"], wikidata_entities)
                            if resolved:
                                units.used_units.add(resolved)
                                val = {**val, "unit": resolved}
                wikidata_section[key] = val
        if wikidata_section:
            data["wikidata"] = wikidata_section

    # Top-level rather than under `wikidata`: a cited constant or a computed
    # estimate outranks Wikidata here, so most bodies' temperature no longer
    # comes from there at all.
    temperatures = temperature_block(
        obj.id,
        _wikidata_readings(extracted, units, obj.id),
        heliocentric_distance_au(orbit.get("a"), obj.parent_id),
        sbdb.albedo if sbdb else None,
    )
    if temperatures is not None:
        data["temperatures"] = temperatures
        units.used_units.add("kelvin")

    return data


def _build_localized(
    obj: Object,
    names: Names,
    parent: Names | None,
    links: Mapping[str, Names],
    lang: str,
    wikidata_entities: WikidataEntityCache,
    wd: WikidataEntity | None,
    extracted: dict,
    wiki_summary: WikipediaSummary | None,
) -> dict:
    """Build the per-language JSON dict for an object. ``parent`` names the
    host of a moon; ``links`` names the pages it links to, by page id."""
    data: dict = {}
    if name := names.langs.get(lang):
        data["name"] = name
    if parent is not None and (name := parent.get(lang)) != parent.name:
        data["parent_name"] = name
    if link_names := overrides_in(links, lang):
        data["link_names"] = link_names

    if wd:
        desc = wd["descriptions"].get(lang)
        if desc:
            data["description"] = desc
        aliases = wd["aliases"].get(lang)
        if aliases:
            data["aliases"] = aliases

    if extracted:
        for claim in ENTITY_REF_CLAIMS:
            if claim.key not in extracted:
                continue
            if claim.multiple:
                refs: list[dict] = []
                for qid in extracted[claim.key]:
                    ref = resolve_entity_ref(qid, lang, wikidata_entities)
                    if ref is None:
                        continue
                    attach_country_group_link(ref, qid)
                    attach_launch_vehicle_group_link(ref, qid)
                    attach_ground_place_link(ref, qid)
                    refs.append(ref.to_dict())
                if refs:
                    data[claim.key] = refs
            else:
                qid = extracted[claim.key]
                ref = resolve_entity_ref(qid, lang, wikidata_entities)
                if ref:
                    attach_country_group_link(ref, qid)
                    attach_launch_vehicle_group_link(ref, qid)
                    attach_ground_place_link(ref, qid)
                    data[claim.key] = ref.to_dict()

    if "launch_vehicle" not in data and (log := _payload_launch(obj)) is not None:
        ref = launchlog_vehicle_ref(log.lv_type, lang, wikidata_entities)
        if ref is not None:
            data["launch_vehicle"] = ref.to_dict()

    if obj.norad_cat_id is not None and obj.satcat is not None:
        # SATCAT-derived refs overwrite Wikidata-derived ones (e.g. launch_site)
        # since SATCAT is the authoritative source for satellite metadata.
        data.update(
            build_satcat_localized(
                obj.satcat, lang, wikidata_entities, own_craft=satcat_describes(obj)
            )
        )

    if wiki_summary:
        data["wikipedia"] = wiki_summary.to_dict()

    # Only the locales with an article for a given ring get an entry; the panel
    # falls back to the global name and PDS note for the rest.
    ring_features = ring_feature_localized(obj.id, lang, wikidata_entities)
    if ring_features:
        data["ring_features"] = ring_features
    ring_system = ring_system_localized(obj.id, lang, wikidata_entities)
    if ring_system:
        data["ring_system"] = ring_system

    # The Structure tab's two blurbs. Which sections exist is the tab's call,
    # not ours — a blurb for a section it doesn't draw simply goes unread.
    interior_page = interior_page_localized(obj.id, lang)
    if interior_page:
        data["interior_page"] = interior_page
    atmosphere_page = atmosphere_page_localized(obj.id, lang)
    if atmosphere_page:
        data["atmosphere_page"] = atmosphere_page
    # The Probes tab's blurb; the tab itself exists only where events target the body.
    probes_page = exploration_page_localized(obj.id, lang)
    if probes_page:
        data["probes_page"] = probes_page

    return data
