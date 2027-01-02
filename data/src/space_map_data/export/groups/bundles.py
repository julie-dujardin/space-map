"""Per-group bundle files: __global__ + per-locale, hash-bucketed by slug.

Same bucketing scheme as object bundles (sha256 first-4-bytes-be % N) so the
frontend reuses ``hashBucket``.
"""

import gzip
import logging
import math
from collections.abc import Callable, Sequence
from pathlib import Path

import orjson

from space_map_data.constants.categories import (
    CATEGORY_BY_SLUG,
    CATEGORY_TAB_PAGES,
    CONSTELLATIONS_SLUG,
    DEBRIS_SLUG,
    ROCKETS_SLUG,
    SATELLITES_SLUG,
    category_tab_key,
)
from space_map_data.constants.earth_sats.constellations import (
    CONSTELLATION_BY_SLUG,
    CONSTELLATION_SLUG_PREFIX,
    DEBRIS_CONSTELLATION_SLUGS,
)
from space_map_data.constants.earth_sats.launch_sites import (
    LAUNCH_SITE_BY_CODE,
    LAUNCH_SITE_BY_SLUG,
)
from space_map_data.constants.earth_sats.launch_vehicles import (
    GCAT_LV_TYPE_TO_QID,
    LAUNCH_VEHICLE_BY_CONSTELLATION,
    LAUNCH_VEHICLE_BY_SLUG,
)
from space_map_data.constants.earth_sats.manufacturers import (
    MANUFACTURER_BY_CONSTELLATION,
)
from space_map_data.constants.earth_sats.operators import OPERATOR_BY_CONSTELLATION
from space_map_data.constants.earth_sats.orbit_class import LAGRANGE_CLASSES
from space_map_data.constants.earth_sats.organizations import (
    ORGANIZATION_BY_SLUG,
    ORGANIZATION_SLUG_PREFIX,
)
from space_map_data.constants.earth_sats.satellite_models import BUS_BY_SLUG
from space_map_data.constants.nomenclature.feature_types import (
    FEATURE_TYPE_CODE_BY_SLUG,
    FEATURE_TYPES,
)
from space_map_data.constants.planets.wikidata import VALUE_CHART_PAGES
from space_map_data.constants.providers import LANGUAGES
from space_map_data.constants.stars.constellations import (
    UNPAGED_CULTURE_PARENTS,
    sky_page_culture,
)
from space_map_data.constants.stars.cultures import (
    IAU_SKY_CULTURE,
    SKY_CULTURE_SLUG_PREFIX,
)
from space_map_data.constants.stars.families import FAMILY_NAMES, FAMILY_SLUG_PREFIX
from space_map_data.export.groups import (
    galaxy_family,
    nebula_family,
    planet_family,
    star_family,
)
from space_map_data.export.groups.feature_type import FeatureTypeStats
from space_map_data.export.groups.launch_site import LaunchSiteStats
from space_map_data.export.groups.launch_vehicle import LaunchVehicleStats, RocketsPage
from space_map_data.export.groups.membership import GroupSatcatStats
from space_map_data.export.groups.registry import (
    BUS_SLUG_PREFIX,
    CAPITALIZED_LABEL_TYPES,
    CLASS_SLUG_PREFIX,
    GROUP_BY_SLUG,
    GROUPS,
    LAUNCH_SITE_SLUG_PREFIX,
    LAUNCH_VEHICLE_SLUG_PREFIX,
    SMALL_BODY_FLAG_SLUG_PREFIX,
    Group,
    GroupCategory,
    GroupType,
)
from space_map_data.export.groups.small_body import LargestBody
from space_map_data.export.groups.stats import GroupExtraStats
from space_map_data.export.images import (
    collect_group_images,
    collect_object_images,
    collect_star_images,
    localized_image_titles,
    object_image_count,
)
from space_map_data.export.names import Names, feature_type_titles
from space_map_data.export.notable import (
    CraftModel,
    NotableObject,
    notable_descriptions,
    notable_entries,
    notable_names,
    notable_system_names,
)
from space_map_data.export.objects.wikidata_claims import (
    attach_country_group_link,
    extract_claims,
    launchlog_vehicle_ref,
    resolve_entity_ref,
)
from space_map_data.export.objects.wikipedia import (
    WikipediaSummary,
    load_wikipedia_sections_for_qid,
    load_wikipedia_summaries_for_qid,
)
from space_map_data.export.objects.writer import hash_bucket
from space_map_data.export.wikidata import WikidataEntityCache, entity_label

logger = logging.getLogger(__name__)

K_GLOBAL = 1000
K_LOCALIZED = 600
# Both lists are paginated in the frontend (8 rows a page), so these are sized
# to a few pages of tail rather than to what fits on screen at once.
_TOP_LAUNCH_SITES = 24
_TOP_CONSTELLATIONS = 24
# The Satellites category page devotes a whole section to constellations, so it
# lists more than the per-group breakdown does.
_CATEGORY_TOP_CONSTELLATIONS = 40


_FLAG_PHA_SLUG = f"{SMALL_BODY_FLAG_SLUG_PREFIX}pha"


def _sky_page_parent(group: Group) -> str | None:
    """The page above a constellation or culture page."""
    if group.type is GroupType.SKY_CULTURE:
        return CONSTELLATIONS_SLUG
    if group.type is not GroupType.SKY_CONSTELLATION:
        return None
    key = sky_page_culture(group.slug) or IAU_SKY_CULTURE
    return f"{SKY_CULTURE_SLUG_PREFIX}{UNPAGED_CULTURE_PARENTS.get(key, key)}"


# The breadcrumb of a family page climbs its parent families.
_FAMILY_PAGES = {
    GroupType.STAR_FAMILY: star_family.PAGES,
    GroupType.PLANET_FAMILY: planet_family.PAGES,
    GroupType.GALAXY_FAMILY: galaxy_family.PAGES,
    GroupType.NEBULA_FAMILY: nebula_family.PAGES,
}

# Lagrange classes name from frontend i18n (Wikidata label is the bare "L1"/"L2").
_LAGRANGE_CLASS_SLUGS = frozenset(
    f"{CLASS_SLUG_PREFIX}{cls.name}" for cls in LAGRANGE_CLASSES
)


# A collection's Images tab is one shelf per member. Two rankings feed it: the
# notable order the rest of the page uses, and the best-photographed members of
# the whole collection — notable or not, so a collection none of whose members
# are notable still gets shelves.
MEMBER_GALLERY_COUNT = 8
MEMBER_GALLERY_IMAGES = 8
# How deep the by-pictures ranking is resolved. It ranks on the raw selection,
# which over-counts whatever has no bundle, so it reaches past
# MEMBER_GALLERY_COUNT to cover the members that come back empty.
MEMBER_GALLERY_CANDIDATES = 24


def _member_galleries(
    members: Sequence[NotableObject] | None,
    own_images: list[dict] | None,
    member_ids: Sequence[str] | None,
    subjects: dict[str, Names] | None = None,
) -> list[dict] | None:
    """One image shelf per member, keyed and subjected by its id.

    Group and feature members are skipped — they route elsewhere. Files the
    group's own gallery already shows are dropped too. Each shelf carries its
    subject's name: most shelf subjects are not notable members, so the
    notable list the page already localizes cannot name them.
    """
    pools: dict[str, list[dict]] = {}
    # A star or a planet has its pictures by its QID.
    qids = {m.object_id: m.wikidata_qid for m in members or () if m.extrasolar}

    def pool(object_id: str) -> list[dict]:
        if object_id not in pools:
            qid = qids.get(object_id)
            pools[object_id] = (
                collect_star_images(qid) if qid else collect_object_images(object_id)
            ) or []
        return pools[object_id]

    def picture_count(object_id: str) -> int:
        if object_id in qids:
            return len(pool(object_id))
        return object_image_count(object_id)

    # Insertion order is the notable ranking.
    notable = [
        m.object_id
        for m in members or ()
        if m.object_id and m.group_slug is None and m.feature_id is None
    ]
    # Notable members stay in the by-pictures ranking even when the collection
    # has no membership index of its own — they are the only pool it then has.
    ranked = sorted(
        dict.fromkeys((*notable, *(member_ids or ()))),
        key=picture_count,
        reverse=True,
    )
    chosen = dict.fromkeys(
        _first_with_pictures(notable, pool, MEMBER_GALLERY_COUNT)
        + _first_with_pictures(
            ranked[:MEMBER_GALLERY_CANDIDATES], pool, MEMBER_GALLERY_COUNT
        )
    )

    seen = {entry["file"] for entry in own_images or ()}
    galleries = []
    for oid in chosen:
        images = [entry for entry in pools[oid] if entry["file"] not in seen][
            :MEMBER_GALLERY_IMAGES
        ]
        if images:
            seen.update(entry["file"] for entry in images)
            shelf = {"key": oid, "subject": oid, "images": images}
            if subject := (subjects or {}).get(oid):
                shelf["name"] = subject.name
            galleries.append(shelf)
    return galleries or None


def _gallery_subject_names(
    galleries: list[dict] | None, subjects: dict[str, Names] | None, lang: str
) -> dict[str, str]:
    """Shelf-subject names in ``lang``, only where they differ from the global
    name."""
    out: dict[str, str] = {}
    for shelf in galleries or ():
        subject = (subjects or {}).get(shelf["key"])
        if subject is not None and (name := subject.get(lang)) != subject.name:
            out[shelf["key"]] = name
    return out


def _first_with_pictures(
    object_ids: Sequence[str],
    pool: Callable[[str], list[dict]],
    limit: int,
) -> list[str]:
    """The first ``limit`` ids that resolve to at least one picture."""
    out: list[str] = []
    for object_id in object_ids:
        if len(out) == limit:
            break
        if pool(object_id):
            out.append(object_id)
    return out


def _build_global(
    group: Group,
    member_count: int,
    sitelinks_count: int,
    extracted: dict | None,
    stats: GroupSatcatStats | None,
    discovery_histogram: dict[int, int] | None,
    launch_histogram_override: dict[int, int] | None,
    images: list[dict] | None,
    largest_body: LargestBody | None,
    pha_count: int,
    named_count: int,
    notable_members: list[dict] | None,
    probes: list[dict] | None,
    chart_rows: dict[str, list[dict]] | None,
    primary_id: str | None,
    lv_stats: LaunchVehicleStats | None,
    orbit_classes: list[str] | None,
    ft_stats: FeatureTypeStats | None,
    extra_stats: GroupExtraStats | None,
    galleries: list[dict] | None,
    site_stats: LaunchSiteStats | None,
) -> dict:
    data: dict = {
        "slug": group.slug,
        "type": str(group.type),
        "applies_to": str(group.applies_to),
        "member_count": member_count,
    }
    if parent_category := _category_parent(group):
        data["parent_category"] = parent_category
    if (pages := _FAMILY_PAGES.get(group.type)) and (
        parents := pages.parent_slugs(group.slug)
    ):
        data["parent_families"] = parents
    if group.type is GroupType.STAR_FAMILY:
        data["family_tree"] = star_family.TREE_OF[
            group.slug.removeprefix(star_family.PAGES.prefix)
        ]
    if parent_group := _sky_page_parent(group):
        data["parent_group"] = parent_group
    if group.wikidata_qid:
        data["wikidata_qid"] = group.wikidata_qid
    # Wikidata prominence — the catalog index's cross-kind ranking tiebreaker,
    # so collection results order by notability rather than ingest order.
    if sitelinks_count:
        data["sitelinks_count"] = sitelinks_count
    if group.fallback_url:
        data["url"] = group.fallback_url
    if group.type is GroupType.ORGANIZATION:
        org = ORGANIZATION_BY_SLUG.get(
            group.slug.removeprefix(ORGANIZATION_SLUG_PREFIX)
        )
        if org:
            data["roles"] = list(org.roles)
    if group.type is GroupType.CONSTELLATION:
        spec = CONSTELLATION_BY_SLUG.get(
            group.slug.removeprefix(CONSTELLATION_SLUG_PREFIX)
        )
        if spec and spec.category:
            data["categories"] = [str(c) for c in spec.category]
    # The orbit zone(s) this constellation calls home, so it lists among its
    # zone's members in the catalog index.
    if orbit_classes:
        data["orbit_classes"] = orbit_classes
    if stats:
        if stats.launch_histogram:
            data["launch_histogram"] = {
                str(year): n for year, n in sorted(stats.launch_histogram.items())
            }
        if stats.first_launch_date:
            data["first_launch_date"] = stats.first_launch_date
        if stats.active:
            data["active_count"] = stats.active
        if stats.decayed:
            data["decayed_count"] = stats.decayed
    # Categories carry no GroupSatcatStats; their satellite launch chart comes
    # in via the override instead of the per-group stats above.
    if "launch_histogram" not in data and launch_histogram_override:
        data["launch_histogram"] = {
            str(year): n for year, n in sorted(launch_histogram_override.items())
        }
    # Launch vehicles: the launchlog is the authoritative launch history (the
    # satcat stats above only see spent stages still catalogued in orbit), so
    # it overrides the histogram + first launch and adds launch-level facts.
    if lv_stats is not None:
        data["launch_count"] = lv_stats.launch_count
        if lv_stats.payload_count:
            data["payload_count"] = lv_stats.payload_count
        if lv_stats.success_count:
            data["success_count"] = lv_stats.success_count
        if lv_stats.failure_count:
            data["failure_count"] = lv_stats.failure_count
        if lv_stats.last_launch_date:
            data["last_launch_date"] = lv_stats.last_launch_date
        if lv_stats.first_launch_date:
            data["first_launch_date"] = lv_stats.first_launch_date
        if lv_stats.launch_histogram:
            data["launch_histogram"] = {
                str(year): n for year, n in sorted(lv_stats.launch_histogram.items())
            }
        if lv_stats.failure_histogram:
            data["failure_histogram"] = {
                str(year): n for year, n in sorted(lv_stats.failure_histogram.items())
            }
        if lv_stats.variants:
            data["variants"] = lv_stats.variants
        if lv_stats.reusable_vehicles:
            data["reusable_vehicles"] = lv_stats.reusable_vehicles
    # Feature types: the roll-up behind an ft- page. member_count
    # already carries the feature tally, so only the extras land here. The
    # Surface Features meta node fills only the two counts.
    if ft_stats is not None:
        if group.type is GroupType.FEATURE_TYPE:
            data["source"] = ft_stats.source
        data["body_count"] = ft_stats.body_count
        if ft_stats.type_count:
            data["feature_type_count"] = ft_stats.type_count
        if ft_stats.families:
            data["feature_families"] = ft_stats.families
        if ft_stats.naming_origins:
            data["naming_origins"] = ft_stats.naming_origins
        if ft_stats.bodies:
            data["feature_bodies"] = ft_stats.bodies
        if ft_stats.largest:
            data["largest_feature"] = ft_stats.largest
        if ft_stats.median_diameter_km is not None:
            data["median_diameter_km"] = ft_stats.median_diameter_km
        if ft_stats.first_approval:
            data["first_approval_date"] = ft_stats.first_approval
        if ft_stats.last_approval:
            data["last_approval_date"] = ft_stats.last_approval
        if ft_stats.approval_histogram:
            data["approval_histogram"] = {
                str(year): n for year, n in ft_stats.approval_histogram.items()
            }
    # Launch sites: the GCAT places this SATCAT range covers, each with its own
    # point and pads. There is no range-level coordinate — see the module for
    # why a single pin for a range would be arbitrary.
    if site_stats is not None:
        if site_stats.sites:
            data["gcat_sites"] = site_stats.sites
        if site_stats.pad_count:
            data["pad_count"] = site_stats.pad_count
        if site_stats.launch_count:
            data["launch_count"] = site_stats.launch_count
    if discovery_histogram:
        data["discovery_histogram"] = {
            str(year): n for year, n in sorted(discovery_histogram.items())
        }
    if largest_body is not None:
        data["largest_body"] = {
            "name": largest_body.names.name,
            "diameter_km": largest_body.diameter_km,
            "primary_type": "object",
            "primary_id": largest_body.object_id,
        }
    # Only asteroid classes + the Asteroids category carry a named count.
    if named_count:
        data["named_count"] = named_count
    if pha_count and group.slug != _FLAG_PHA_SLUG:
        data["pha"] = {
            "n": pha_count,
            "primary_type": "group",
            "primary_id": _FLAG_PHA_SLUG,
        }
    if notable_members:
        data["notable_members"] = notable_members
    # Probes sent to any member — the per-body list read one collection out.
    # Same field names as an object bundle so the drawer reads one shape.
    if probes:
        data["probes"] = probes
        data["probe_count"] = len(probes)
    # Bar-chart rows a category page draws under its members: moons per
    # planet, probes per target. Each producer names its own bundle field.
    if chart_rows:
        data.update(chart_rows)
    # Focus redirect for mission pages (fly to the primary probe, not a filter).
    if primary_id:
        data["primary"] = {"primary_type": "object", "primary_id": primary_id}
    # Page-specific stat-row facts (medians, moon totals, mission status).
    if extra_stats is not None:
        data.update(extra_stats.to_dict())
    if extracted:
        websites = extracted.get("website")
        if websites:
            data["website"] = websites[0]
        # The item of a feature type dates the first of its kind, not a founding.
        if group.type is not GroupType.FEATURE_TYPE:
            if inception := extracted.get("inception"):
                data["inception"] = inception
            if dissolved := extracted.get("dissolved"):
                data["dissolved"] = dissolved
    if images:
        data["images"] = images
    # One shelf per member, beside the collection's own pictures.
    if galleries:
        data["galleries"] = galleries
    return data


def _tab_text(qid: str, wikidata_entities: WikidataEntityCache) -> dict[str, dict]:
    """The name, description and Wikipedia text of a tab's item, by language,
    as a group page has its own."""
    wd = wikidata_entities.get_referenced(qid)
    summaries = load_wikipedia_summaries_for_qid(qid)
    summaries.update(load_wikipedia_sections_for_qid(qid))
    out: dict[str, dict] = {}
    for lang in LANGUAGES:
        text: dict = {}
        if wd and (name := entity_label(wd, lang)):
            text["name"] = name
        if wd and (description := wd["descriptions"].get(lang)):
            text["description"] = description
        if summary := summaries.get(lang):
            text["wikipedia"] = summary.to_dict()
        if text:
            out[lang] = text
    return out


def _group_entity(group: Group, wikidata_entities: WikidataEntityCache):
    """The group's own Wikidata entity.

    Feature types are preloaded separately for the nomenclature popover, so a
    ft- page renders before the group-QID download pass has seeded ``referenced/``.
    """
    if group.type is GroupType.FEATURE_TYPE:
        wd = wikidata_entities.get_feature_type(group.wikidata_qid)
        if wd is not None:
            return wd
    return wikidata_entities.get_referenced(group.wikidata_qid)


def _prettify_slug(slug: str, prefix: str) -> str:
    """Title-cased fallback label from a kebab slug ("const-tianqi" → "Tianqi")."""
    return slug.removeprefix(prefix).replace("-", " ").title()


def _fallback_group_name(group: Group) -> str | None:
    """Display name for a QID-less group, from the static constants.

    Orbit classes and countries are left nameless here — the frontend resolves
    those from i18n / the ISO code — so this returns None for those types.
    """
    if group.type is GroupType.CONSTELLATION:
        spec = CONSTELLATION_BY_SLUG.get(
            group.slug.removeprefix(CONSTELLATION_SLUG_PREFIX)
        )
        # The TLE name prefix ("SITRO-AIS", "TIANQI-") is the best label; drop
        # any trailing separator left from the prefix match.
        if spec and isinstance(spec.prefix, str) and (p := spec.prefix.strip(" -_")):
            return p
        return _prettify_slug(group.slug, CONSTELLATION_SLUG_PREFIX)
    if group.type is GroupType.ORGANIZATION:
        org = ORGANIZATION_BY_SLUG.get(
            group.slug.removeprefix(ORGANIZATION_SLUG_PREFIX)
        )
        if org:
            return org.name
    if group.type is GroupType.BUS:
        bus = BUS_BY_SLUG.get(group.slug.removeprefix(BUS_SLUG_PREFIX))
        if bus and bus.also_known_as:
            return bus.also_known_as[0]
    if group.type is GroupType.LAUNCH_SITE:
        site = LAUNCH_SITE_BY_SLUG.get(group.slug.removeprefix(LAUNCH_SITE_SLUG_PREFIX))
        if site:
            return site.name
    if group.type is GroupType.FEATURE_TYPE:
        # Four codes have no Wikidata entry (CL, LF, LO, ST); the IAU singular
        # is the only name they'll ever have.
        code = FEATURE_TYPE_CODE_BY_SLUG.get(group.slug)
        if code:
            return FEATURE_TYPES[code].singular
    if group.type is GroupType.LAUNCH_VEHICLE:
        lv = LAUNCH_VEHICLE_BY_SLUG.get(
            group.slug.removeprefix(LAUNCH_VEHICLE_SLUG_PREFIX)
        )
        if lv and lv.name:
            return lv.name
        return _prettify_slug(group.slug, LAUNCH_VEHICLE_SLUG_PREFIX)
    if group.type is GroupType.STAR_FAMILY:
        return FAMILY_NAMES.get(group.slug.removeprefix(FAMILY_SLUG_PREFIX))
    return None


def group_name(
    group: Group,
    lang: str,
    wikidata_entities: WikidataEntityCache,
    page_names: Names | None = None,
) -> str | None:
    """The name of a group's page in ``lang``. Its chips on other pages show
    the same name. None where the frontend names the group."""
    # Categories carry a hand-set plural name (the Wikidata label is singular
    # and lower-case, e.g. "planet").
    if group.type is GroupType.CATEGORY:
        if spec := CATEGORY_BY_SLUG.get(group.slug):
            return spec.name
    # A split comet and a mission have the names that their fragments and
    # probes give them (`export.names`).
    elif page_names is not None:
        return page_names.get(lang)
    elif group.type is GroupType.FEATURE_TYPE and (
        titles := feature_type_titles(FEATURE_TYPE_CODE_BY_SLUG[group.slug])
    ):
        return titles[lang]
    # Orbit classes take their names from the frontend's i18n, not the
    # Wikidata label (IMB/MBA/OMB → "asteroid belt"; EL1/EL2 → bare "L1"/"L2").
    elif (
        group.wikidata_qid
        and group.type is not GroupType.ORBIT_CLASS
        and group.slug not in _LAGRANGE_CLASS_SLUGS
        and (name := entity_label(_group_entity(group, wikidata_entities), lang))
    ):
        if group.type in CAPITALIZED_LABEL_TYPES:
            name = name[:1].upper() + name[1:]
        return name
    # The curated constant, so that no page or chip shows the raw slug.
    return _fallback_group_name(group)


def _build_localized(
    group: Group,
    lang: str,
    wikidata_entities: WikidataEntityCache,
    wiki_summaries: dict[str, WikipediaSummary],
    extracted: dict | None,
    stats: GroupSatcatStats | None,
    child_slugs: list[str] | None,
    member_counts: dict[str, int],
    child_counts: dict[str, int] | None = None,
    page_names: Names | None = None,
    lv_stats: LaunchVehicleStats | None = None,
    constellation_counts: dict[str, int] | None = None,
    ft_stats: FeatureTypeStats | None = None,
    site_stats: LaunchSiteStats | None = None,
    body_names: dict[str, Names] | None = None,
    group_names: dict[str, Names] | None = None,
) -> dict:
    data: dict = {}
    if name := group_name(group, lang, wikidata_entities, page_names):
        data["name"] = name
    parent_names = (group_names or {}).get(_sky_page_parent(group) or "")
    if parent_names:
        data["parent_group_name"] = parent_names.get(lang)
    if group.wikidata_qid:
        wd = _group_entity(group, wikidata_entities)
        # A culture borrows its article, and the item describes the article.
        if (
            wd
            and group.type is not GroupType.SKY_CULTURE
            and (desc := wd["descriptions"].get(lang))
        ):
            data["description"] = desc
    summary = wiki_summaries.get(lang)
    if summary:
        data["wikipedia"] = summary.to_dict()
    operators = _operator_refs_for_group(group, lang, wikidata_entities)
    if operators:
        data["operators"] = operators
    manufacturers = _manufacturer_refs_for_group(group, lang, wikidata_entities)
    if manufacturers:
        data["manufacturers"] = manufacturers
    if extracted:
        # Country pages don't show their own country of origin (it's themselves).
        if group.type is not GroupType.COUNTRY:
            country_qids = extracted.get("country_of_origin")
            if country_qids:
                country_refs: list[dict] = []
                for qid in country_qids:
                    ref = resolve_entity_ref(qid, lang, wikidata_entities)
                    if ref is None:
                        continue
                    attach_country_group_link(ref, qid)
                    country_refs.append(ref.to_dict())
                if country_refs:
                    data["country_of_origin"] = country_refs
        instance_qids = extracted.get("instance_of")
        if instance_qids and group.type is not GroupType.SKY_CULTURE:
            instance_refs = [
                r.to_dict()
                for qid in instance_qids
                if (r := resolve_entity_ref(qid, lang, wikidata_entities))
            ]
            if instance_refs:
                data["instance_of"] = instance_refs
    # Skip self-breakdown (a launch-site page can't list itself as a top site).
    if stats and stats.launch_sites and group.type is not GroupType.LAUNCH_SITE:
        sites = _launch_site_refs(stats.launch_sites, lang, wikidata_entities)
        if sites:
            data["launch_sites"] = sites
    if stats and stats.constellations and group.type is not GroupType.CONSTELLATION:
        constellations = _constellation_refs(
            stats.constellations, lang, wikidata_entities
        )
        if constellations:
            data["constellations"] = constellations
    # Categories carry no GroupSatcatStats; the Satellites page's constellation
    # counts arrive separately and show a longer list than a per-group breakdown.
    elif constellation_counts:
        constellations = _constellation_refs(
            constellation_counts, lang, wikidata_entities, _CATEGORY_TOP_CONSTELLATIONS
        )
        if constellations:
            data["constellations"] = constellations
    if child_slugs:
        child_groups = _child_group_refs(
            child_slugs,
            lang,
            wikidata_entities,
            member_counts,
            child_counts,
            group_names,
        )
        if child_groups:
            data["child_groups"] = child_groups
    if (
        ft_stats is not None
        and ft_stats.largest_names is not None
        and (name := ft_stats.largest_names.get(lang)) != ft_stats.largest_names.name
    ):
        data["largest_feature_name"] = name
    # The bodies that the charts and the largest-body card name.
    named = {**(ft_stats.body_names if ft_stats else {}), **(body_names or {})}
    localized_names = {
        object_id: name
        for object_id, names in named.items()
        if (name := names.get(lang)) != names.name
    }
    if localized_names:
        data["body_names"] = localized_names
    if lv_stats and lv_stats.variants:
        variant_refs = _variant_refs(lv_stats.variants, lang, wikidata_entities)
        if variant_refs:
            data["variant_refs"] = variant_refs
    if lv_stats and lv_stats.reusable_vehicle_qids:
        reusable_refs = {
            name: ref.to_dict()
            for name, qid in lv_stats.reusable_vehicle_qids.items()
            if (ref := resolve_entity_ref(qid, lang, wikidata_entities))
            and ref.wikipedia
        }
        if reusable_refs:
            data["reusable_vehicle_refs"] = reusable_refs
    if site_stats is not None and site_stats.sites:
        pad_refs = _pad_refs(site_stats.sites, lang, wikidata_entities)
        if pad_refs:
            data["pad_refs"] = pad_refs
    return data


def _value_chart_refs(
    charts: list[dict], lang: str, wikidata_entities: WikidataEntityCache
) -> dict[str, dict[str, dict]]:
    """The localized Wikipedia ref of each linked value chart's title (key
    "") and labels, by chart key; a chart or label with no article in `lang`
    has none."""
    out = {}
    for chart in charts:
        pages = VALUE_CHART_PAGES.get(chart["key"], {})
        refs = {
            label: ref.to_dict()
            for label in ("", *chart.get("labels", ()))
            if (qid := pages.get(label))
            and (ref := resolve_entity_ref(qid, lang, wikidata_entities))
            and ref.wikipedia
        }
        if refs:
            out[chart["key"]] = refs
    return out


def _pad_refs(
    sites: list[dict], lang: str, wikidata_entities: WikidataEntityCache
) -> dict[str, dict]:
    """Localized Wikipedia ref per pad, keyed by GCAT pad code.

    Used only for the link — pad rows keep their GCAT code as the label,
    because a Wikipedia title is often the parent complex's and would collapse
    pads GCAT keeps apart.
    """
    out: dict[str, dict] = {}
    for site in sites:
        for pad in site.get("pads", ()):
            qid = pad.get("qid")
            if not qid or pad["code"] in out:
                continue
            ref = resolve_entity_ref(qid, lang, wikidata_entities)
            if ref and ref.wikipedia:
                out[pad["code"]] = ref.to_dict()
    return out


def _variant_refs(
    variants: list[dict], lang: str, wikidata_entities: WikidataEntityCache
) -> dict[str, dict]:
    """Localized Wikipedia ref per breakdown variant, keyed by GCAT name.

    Only variants matched to a more-specific QID with a sitelink; the breakdown
    keeps the GCAT string as its label and uses this just for the link.
    """
    out: dict[str, dict] = {}
    for entry in variants:
        qid = GCAT_LV_TYPE_TO_QID.get(entry["name"])
        if not qid:
            continue
        ref = resolve_entity_ref(qid, lang, wikidata_entities)
        if ref and ref.wikipedia:
            out[entry["name"]] = ref.to_dict()
    return out


def _child_group_refs(
    child_slugs: list[str],
    lang: str,
    wikidata_entities: WikidataEntityCache,
    member_counts: dict[str, int],
    child_counts: dict[str, int] | None = None,
    group_names: dict[str, Names] | None = None,
) -> list[dict]:
    """Child-group links for a parent page, with localized names + counts.

    ``child_counts`` overrides the displayed count per child slug: a
    constellation's chips count within it, the Spacecraft page's rocket chips
    their payloads. Falls back to ``member_counts``.
    """
    refs: list[dict] = []
    for slug in child_slugs:
        child = GROUP_BY_SLUG.get(slug)
        if child is None:
            continue
        page_names = (group_names or {}).get(slug)
        name = group_name(child, lang, wikidata_entities, page_names) or slug
        n = member_counts.get(slug, 0)
        if child_counts is not None and slug in child_counts:
            n = child_counts[slug]
        refs.append(
            {
                "name": name,
                "n": n,
                "primary_type": "group",
                "primary_id": slug,
                "role": str(child.type),
            }
        )
    return refs


def _rockets_lists(
    page: RocketsPage, lang: str, wikidata_entities: WikidataEntityCache
) -> dict[str, list[dict]]:
    def groups(counts: dict[str, int]) -> list[dict]:
        refs = _child_group_refs(list(counts), lang, wikidata_entities, counts)
        return [{k: v for k, v in ref.items() if k != "role"} for ref in refs]

    return {
        "launch_countries": groups(page.countries),
        "launch_sites": groups(page.sites)[:_TOP_LAUNCH_SITES],
        "leo_capacities": [
            {"n": kg, **ref.to_dict()}
            for lv_type, kg in page.capacities
            if (ref := launchlog_vehicle_ref(lv_type, lang, wikidata_entities))
        ],
    }


def _launch_site_refs(
    counts: dict[str, int],
    lang: str,
    wikidata_entities: WikidataEntityCache,
) -> list[dict]:
    """Top sites with localized ref + count; unknown codes dropped."""
    if len(counts) > _TOP_LAUNCH_SITES:
        logger.debug(
            "Launch sites: charting the top %d of %d", _TOP_LAUNCH_SITES, len(counts)
        )
    top = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:_TOP_LAUNCH_SITES]
    out: list[dict] = []
    for code, n in top:
        spec = LAUNCH_SITE_BY_CODE.get(code)
        if not spec:
            continue
        name = spec.name
        if spec.wikidata_qid:
            ref = resolve_entity_ref(spec.wikidata_qid, lang, wikidata_entities)
            if ref is not None and ref.name:
                name = ref.name
        out.append(
            {
                "n": n,
                "name": name,
                "primary_type": "group",
                "primary_id": f"{LAUNCH_SITE_SLUG_PREFIX}{spec.slug}",
            }
        )
    return out


def _category_parent(group: Group) -> str | None:
    """Category page an Earth-orbiter group breadcrumbs to.

    A rocket (``lv-``) sits under Rockets and a breakup cloud under Debris; every
    other earth-sat group — fleets, operators, launch sites, orbit zones — under
    Satellites.
    None for group types whose parent the frontend derives from the slug prefix.
    """
    if group.applies_to is not GroupCategory.EARTH_SAT:
        return None
    if group.type is GroupType.LAUNCH_VEHICLE:
        return ROCKETS_SLUG
    if (
        group.type is GroupType.CONSTELLATION
        and group.slug.removeprefix(CONSTELLATION_SLUG_PREFIX)
        in DEBRIS_CONSTELLATION_SLUGS
    ):
        return DEBRIS_SLUG
    return SATELLITES_SLUG


def _constellation_refs(
    counts: dict[str, int],
    lang: str,
    wikidata_entities: WikidataEntityCache,
    limit: int = _TOP_CONSTELLATIONS,
) -> list[dict]:
    """Top constellations with localized ref + count; unknown slugs dropped.

    ROCKET constellations emit no ``const-`` page — they surface as ``lv-``
    launch vehicles — so they're rewritten to that slug here rather than
    pointing at a group that doesn't exist.
    """
    if len(counts) > limit:
        logger.debug("Constellations: charting the top %d of %d", limit, len(counts))
    top = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    out: list[dict] = []
    for slug, n in top:
        spec = CONSTELLATION_BY_SLUG.get(slug)
        if not spec:
            continue
        lv = LAUNCH_VEHICLE_BY_CONSTELLATION.get(spec.slug)
        if lv is not None:
            primary_id = f"{LAUNCH_VEHICLE_SLUG_PREFIX}{lv.slug}"
            name, qid = lv.name or lv.slug, lv.qid
        else:
            primary_id = f"{CONSTELLATION_SLUG_PREFIX}{spec.slug}"
            name, qid = spec.slug, spec.wikidata_qid
        if group := GROUP_BY_SLUG.get(primary_id):
            name = group_name(group, lang, wikidata_entities) or name
        # The space stations have no page of their own.
        elif qid:
            name = entity_label(wikidata_entities.get_referenced(qid), lang) or name
        out.append(
            {
                "n": n,
                "name": name,
                "primary_type": "group",
                "primary_id": primary_id,
            }
        )
    return out


def _extract_group_claims(
    group: Group, wikidata_entities: WikidataEntityCache
) -> dict | None:
    """Run the shared object-claim extractor on the group's Wikidata entity."""
    # A country has object claims (population, area) that the extractor
    # cannot read, and its page shows none. The claims of an orbit class, a
    # category or a family (discoverer, named after) are about the concept,
    # not about its members.
    if group.type in (
        GroupType.COUNTRY,
        GroupType.ORBIT_CLASS,
        GroupType.EARTH_ORBIT_CLASS,
        GroupType.CATEGORY,
        GroupType.STAR_FAMILY,
        GroupType.PLANET_FAMILY,
        GroupType.GALAXY_FAMILY,
        GroupType.NEBULA_FAMILY,
    ):
        return None
    if not group.wikidata_qid:
        return None
    wd = wikidata_entities.get_referenced(group.wikidata_qid)
    if not wd:
        return None
    return extract_claims(
        wd["claims"], group.wikidata_qid, wikidata_entities, route_temperature=False
    )


def _operator_refs_for_group(
    group: Group,
    lang: str,
    wikidata_entities: WikidataEntityCache,
) -> list[dict]:
    """Operators of a constellation, resolved as EntityRefs (constants, not P137)."""
    if group.type is not GroupType.CONSTELLATION:
        return []
    operators = OPERATOR_BY_CONSTELLATION.get(
        group.slug.removeprefix(CONSTELLATION_SLUG_PREFIX), []
    )
    refs: list[dict] = []
    for op in operators:
        org_group_slug = f"{ORGANIZATION_SLUG_PREFIX}{op.slug}"
        name = op.name
        if op.wikidata_qid:
            ref = resolve_entity_ref(op.wikidata_qid, lang, wikidata_entities)
            if ref is not None and ref.name:
                name = ref.name
        refs.append(
            {
                "name": name,
                "primary_type": "group",
                "primary_id": org_group_slug,
            }
        )
    return refs


def _manufacturer_refs_for_group(
    group: Group,
    lang: str,
    wikidata_entities: WikidataEntityCache,
) -> list[dict]:
    """Manufacturers of a constellation or bus, resolved as EntityRefs."""
    if group.type is GroupType.CONSTELLATION:
        manufacturers = MANUFACTURER_BY_CONSTELLATION.get(
            group.slug.removeprefix(CONSTELLATION_SLUG_PREFIX), []
        )
    elif group.type is GroupType.BUS:
        bus = BUS_BY_SLUG.get(group.slug.removeprefix(BUS_SLUG_PREFIX))
        manufacturers = [bus.manufacturer] if bus is not None else []
    else:
        return []
    refs: list[dict] = []
    for mfr in manufacturers:
        org_group_slug = f"{ORGANIZATION_SLUG_PREFIX}{mfr.slug}"
        name = mfr.name
        if mfr.wikidata_qid:
            ref = resolve_entity_ref(mfr.wikidata_qid, lang, wikidata_entities)
            if ref is not None and ref.name:
                name = ref.name
        refs.append(
            {
                "name": name,
                "primary_type": "group",
                "primary_id": org_group_slug,
            }
        )
    return refs


def _flatten_membership(
    membership_by_type: dict[GroupType, dict[str, list[str]]],
) -> dict[str, int]:
    """Collapse per-type membership into a single {slug: count} map."""
    return {
        slug: len(ids) for slug, ids in _flatten_member_ids(membership_by_type).items()
    }


def _flatten_member_ids(
    membership_by_type: dict[GroupType, dict[str, list[str]]],
) -> dict[str, list[str]]:
    """Collapse per-type membership into a single {slug: [object_id]} map."""
    return {
        slug: ids for mem in membership_by_type.values() for slug, ids in mem.items()
    }


def _flatten_stats(
    stats_by_type: dict[GroupType, dict[str, GroupSatcatStats]],
) -> dict[str, GroupSatcatStats]:
    return {
        slug: stats
        for per_type in stats_by_type.values()
        for slug, stats in per_type.items()
    }


def write_group_bundles(
    out_dir: Path,
    wikidata_entities: WikidataEntityCache,
    membership_by_type: dict[GroupType, dict[str, list[str]]],
    stats_by_type: dict[GroupType, dict[str, GroupSatcatStats]],
    extra_member_counts: dict[str, int] | None = None,
    extra_histograms: dict[str, dict[int, int]] | None = None,
    extra_launch_histograms: dict[str, dict[int, int]] | None = None,
    extra_largest_bodies: dict[str, LargestBody] | None = None,
    extra_pha_counts: dict[str, int] | None = None,
    extra_stats: dict[str, GroupExtraStats] | None = None,
    extra_named_counts: dict[str, int] | None = None,
    extra_notable_members: dict[str, list[NotableObject]] | None = None,
    extra_member_lists: dict[str, dict[str, list[NotableObject]]] | None = None,
    extra_probes: dict[str, list[NotableObject]] | None = None,
    extra_chart_rows: dict[str, dict[str, list[dict]]] | None = None,
    extra_chart_names: dict[str, dict[str, Names]] | None = None,
    extra_primary_ids: dict[str, str] | None = None,
    gallery_subjects: dict[str, Names] | None = None,
    child_slugs_by_group: dict[str, list[str]] | None = None,
    child_counts_by_group: dict[str, dict[str, int]] | None = None,
    extra_groups: tuple[Group, ...] = (),
    extra_group_names: dict[str, Names] | None = None,
    launch_vehicle_stats: dict[str, LaunchVehicleStats] | None = None,
    rockets_page: RocketsPage | None = None,
    launch_site_stats: dict[str, LaunchSiteStats] | None = None,
    feature_type_stats: dict[str, FeatureTypeStats] | None = None,
    constellation_orbit_classes: dict[str, list[str]] | None = None,
    extra_constellation_counts: dict[str, dict[str, int]] | None = None,
    displacement_metadata: dict[str, dict] | None = None,
    model_slugs: dict[str, str] | None = None,
    craft_models: dict[str, CraftModel] | None = None,
    textured_ids: set[str] | None = None,
    extra_listed_discoveries: dict[str, list[dict]] | None = None,
) -> dict[str, int]:
    """Write groups/__global__/ + groups/{lang}/ bundles and __index__.json.

    The ``extra_*`` dicts carry per-slug stats for group types with no
    membership inverted index (orbit classes, small-body flags). ``extra_groups``
    are DB-derived groups (split-comet families) appended to the static
    registry, with their names in ``extra_group_names``.
    ``extra_member_lists`` are lists of members beside ``notable_members``, by
    slug and bundle field.
    """
    member_counts = _flatten_membership(membership_by_type)
    member_ids = _flatten_member_ids(membership_by_type)
    if extra_member_counts:
        member_counts.update(extra_member_counts)
    satcat_stats = _flatten_stats(stats_by_type)
    global_by_slug: dict[str, dict] = {}
    localized_by_slug: dict[str, dict[str, dict]] = {lang: {} for lang in LANGUAGES}

    for group in (*GROUPS, *extra_groups):
        wiki_summaries = (
            load_wikipedia_summaries_for_qid(group.wikidata_qid)
            if group.wikidata_qid
            else {}
        )
        if group.wikidata_qid:
            # A curated article-section extract overrides the sparse sitelink summary.
            wiki_summaries.update(load_wikipedia_sections_for_qid(group.wikidata_qid))
        extracted = _extract_group_claims(group, wikidata_entities)
        wd = _group_entity(group, wikidata_entities) if group.wikidata_qid else None
        sitelinks_count = len(wd["sitelinks"]) if wd else 0
        images = collect_group_images(group.slug)
        stats = satcat_stats.get(group.slug)
        discovery_histogram = (extra_histograms or {}).get(group.slug)
        launch_histogram_override = (extra_launch_histograms or {}).get(group.slug)
        largest_body = (extra_largest_bodies or {}).get(group.slug)
        pha_count = (extra_pha_counts or {}).get(group.slug, 0)
        named_count = (extra_named_counts or {}).get(group.slug, 0)
        members = (extra_notable_members or {}).get(group.slug)
        member_entries = (
            notable_entries(
                members,
                displacement_metadata,
                model_slugs,
                textured_ids,
                craft_models,
            )
            if members
            else None
        )
        member_lists = {
            name: (
                listed,
                notable_entries(
                    listed,
                    displacement_metadata,
                    model_slugs,
                    textured_ids,
                    craft_models,
                ),
            )
            for name, listed in (extra_member_lists or {}).get(group.slug, {}).items()
        }
        tabs = CATEGORY_TAB_PAGES.get(group.slug, {})
        tab_texts = {
            tab: _tab_text(qid, wikidata_entities) for tab, qid in tabs.items()
        }
        tab_images = {
            tab: found
            for tab in tabs
            if (found := collect_group_images(category_tab_key(group.slug, tab)))
        }
        probes = (extra_probes or {}).get(group.slug)
        probe_entries = (
            notable_entries(probes, craft_models=craft_models) if probes else None
        )
        chart_rows = (extra_chart_rows or {}).get(group.slug)
        lv_stats = (launch_vehicle_stats or {}).get(group.slug)
        ft_stats = (feature_type_stats or {}).get(group.slug)
        # A star or a planet is no DB object, so its shelf takes the names of
        # its member.
        subjects = gallery_subjects
        if members and any(m.extrasolar for m in members):
            subjects = {
                **(gallery_subjects or {}),
                **{m.object_id: m.names for m in members if m.extrasolar},
            }
        # A tab on another item has a shelf of its pictures, which the tab
        # shows as its hero. It stays out of `galleries`: deployed clients
        # title a shelf they do not know by its key.
        own = {entry["file"] for entry in images or ()}
        tab_shelves = {
            tab: kept
            for tab, found in tab_images.items()
            if (kept := [entry for entry in found if entry["file"] not in own])
        }
        shown = [*(images or ()), *(e for kept in tab_shelves.values() for e in kept)]
        galleries = _member_galleries(
            members, shown, member_ids.get(group.slug), subjects
        )
        picture_files = [
            entry["file"]
            for entries in (shown, *(g["images"] for g in galleries or ()))
            for entry in entries
        ]
        global_by_slug[group.slug] = _build_global(
            group,
            member_counts.get(group.slug, 0),
            sitelinks_count,
            extracted,
            stats,
            discovery_histogram,
            launch_histogram_override,
            images,
            largest_body,
            pha_count,
            named_count,
            member_entries,
            probe_entries,
            chart_rows,
            (extra_primary_ids or {}).get(group.slug),
            lv_stats,
            (constellation_orbit_classes or {}).get(group.slug),
            ft_stats,
            (extra_stats or {}).get(group.slug),
            galleries,
            (launch_site_stats or {}).get(group.slug),
        )
        for name, (_, entries) in member_lists.items():
            global_by_slug[group.slug][name] = entries
        # Discoveries the page names below its timeline rather than in it.
        if listed := (extra_listed_discoveries or {}).get(group.slug):
            global_by_slug[group.slug]["listed_discoveries"] = listed
        for tab, qid in tabs.items():
            global_by_slug[group.slug][f"{tab}_qid"] = qid
        if tab_shelves:
            global_by_slug[group.slug]["tab_galleries"] = [
                {"key": tab, "images": kept} for tab, kept in tab_shelves.items()
            ]
        child_slugs = (child_slugs_by_group or {}).get(group.slug)
        child_counts = (child_counts_by_group or {}).get(group.slug)
        page_names = (extra_group_names or {}).get(group.slug)
        constellation_counts = (extra_constellation_counts or {}).get(group.slug)
        body_names = dict((extra_chart_names or {}).get(group.slug, {}))
        if largest_body is not None:
            body_names[largest_body.object_id] = largest_body.names
        for lang in LANGUAGES:
            lang_data = _build_localized(
                group,
                lang,
                wikidata_entities,
                wiki_summaries,
                extracted,
                stats,
                child_slugs,
                member_counts,
                child_counts,
                page_names,
                lv_stats,
                constellation_counts,
                ft_stats,
                (launch_site_stats or {}).get(group.slug),
                body_names,
                extra_group_names,
            )
            member_names = _gallery_subject_names(galleries, subjects, lang)
            if members:
                member_names.update(notable_names(members, lang))
            for listed, _ in member_lists.values():
                member_names.update(notable_names(listed, lang))
            if member_names:
                lang_data["notable_member_names"] = member_names
            if rockets_page and group.slug == ROCKETS_SLUG:
                lang_data.update(_rockets_lists(rockets_page, lang, wikidata_entities))
            if members and (system_names := notable_system_names(members, lang)):
                lang_data["member_system_names"] = system_names
            if probes:
                probe_names = notable_names(probes, lang)
                if probe_names:
                    lang_data["probe_names"] = probe_names
            member_descriptions = {}
            for listed in (
                *([members] if members and member_entries else []),
                *(listed for listed, _ in member_lists.values()),
            ):
                member_descriptions.update(
                    notable_descriptions(listed, lang, wikidata_entities)
                )
            if member_descriptions:
                lang_data["notable_member_descriptions"] = member_descriptions
            for tab, text in tab_texts.items():
                if found := text.get(lang):
                    lang_data[tab] = found
            if extra := (extra_stats or {}).get(group.slug):
                chart_refs = _value_chart_refs(
                    extra.value_charts or [], lang, wikidata_entities
                )
                if chart_refs:
                    lang_data["value_chart_refs"] = chart_refs
            # Only onto an entry that exists for other reasons (mirrors the
            # object writer); covers the group's own pictures and its member
            # shelves in one map, since both key by filename.
            if lang_data:
                titles = localized_image_titles(picture_files, lang)
                if titles:
                    lang_data["image_titles"] = titles
                localized_by_slug[lang][group.slug] = lang_data

    bundle_ns: dict[str, int] = {}
    n_global = (
        max(1, math.ceil(len(global_by_slug) / K_GLOBAL)) if global_by_slug else 0
    )
    bundle_ns["global"] = n_global
    if n_global:
        _write_buckets(out_dir / "groups" / "__global__", global_by_slug, n_global)

    for lang in LANGUAGES:
        by_slug = localized_by_slug[lang]
        n_lang = max(1, math.ceil(len(by_slug) / K_LOCALIZED)) if by_slug else 0
        bundle_ns[lang] = n_lang
        if n_lang:
            _write_buckets(out_dir / "groups" / lang, by_slug, n_lang)

    # __index__.json: small, ungzipped, slug→{type, applies_to, n}. Loaded
    # once to validate /g/<slug> URLs and to render listings without bundle
    # fetches. Member-count "n" lets the chip show "12,062 members" instantly.
    index = {
        slug: {
            "type": data["type"],
            "applies_to": data["applies_to"],
            "n": data["member_count"],
            # Feature types only: the type code, so the frontend maps slug ↔ code
            # (member search filter, feature → type link) off the index it
            # already loads.
            **({"code": code} if (code := FEATURE_TYPE_CODE_BY_SLUG.get(slug)) else {}),
        }
        for slug, data in global_by_slug.items()
    }
    (out_dir / "groups" / "__index__.json").write_bytes(orjson.dumps(index))

    logger.info(
        "Wrote group bundles: %d groups, global N=%d, langs: %s",
        len(global_by_slug),
        n_global,
        ", ".join(
            f"{lang}={bundle_ns[lang]}({len(localized_by_slug[lang])})"
            for lang in LANGUAGES
        ),
    )
    return bundle_ns


def _write_buckets(dir_path: Path, by_slug: dict[str, dict], n: int) -> None:
    buckets: dict[int, dict[str, dict]] = {}
    for slug, data in by_slug.items():
        buckets.setdefault(hash_bucket(slug, n), {})[slug] = data
    dir_path.mkdir(parents=True, exist_ok=True)
    # Drop bucket files from a previous run with a higher bucket count (e.g. an
    # additive --only groups run after a merge shrank the group set). Consumers
    # that glob the directory would otherwise ingest the stale orphans.
    for stale in dir_path.glob("*.json.gz"):
        stale.unlink()
    for b, entries in buckets.items():
        (dir_path / f"{b}.json.gz").write_bytes(gzip.compress(orjson.dumps(entries)))
