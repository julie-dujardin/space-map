"""Group export: per-group bundles + membership index for /g/<slug> pages."""

import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

import orjson
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, joinedload

from space_map_data.constants.categories import (
    COMETS_SLUG,
    DEBRIS_SLUG,
    PLANETS_SLUG,
    PROBES_SLUG,
    ROCKETS_SLUG,
    SATELLITES_SLUG,
    SOLAR_SYSTEM_SLUG,
    SPACECRAFT_SLUG,
    STARS_SLUG,
)
from space_map_data.constants.earth_sats.constellations import (
    CONSTELLATION_BY_SLUG,
    CONSTELLATION_SLUG_PREFIX,
    ConstellationSpec,
)
from space_map_data.constants.providers import BASE_LOCALE, LANGUAGES
from space_map_data.export.extrasolar.skycultures import sky_constellation_names
from space_map_data.export.groups.bundles import group_name, write_group_bundles
from space_map_data.export.groups.categories import (
    build_category_data,
    star_member,
)
from space_map_data.export.groups.earth_sat import (
    EarthOrbitClassStats,
    build_earth_orbit_classes,
    write_earth_orbit_samples,
)
from space_map_data.export.groups.feature_type import build_feature_type_groups
from space_map_data.export.groups.galaxy_family import build_galaxy_family_groups
from space_map_data.export.groups.kind_pages import build_kind_pages
from space_map_data.export.groups.kind_plots import PLANET_FILE, write_kind_plots
from space_map_data.export.groups.launch_site import (
    build_launch_site_stats,
    load_gcat_places,
)
from space_map_data.export.groups.launch_vehicle import (
    build_launch_vehicle_stats,
    build_payload_pages,
    build_rockets_page,
)
from space_map_data.export.groups.membership import (
    NOTABLE_MEMBER_COUNT,
    build_earth_groups_data,
    write_earth_membership,
)
from space_map_data.export.groups.moon_discovery import (
    build_moon_discovery,
    write_moon_discovery,
)
from space_map_data.export.groups.nebula_family import build_nebula_family_groups
from space_map_data.export.groups.planet_family import (
    SolarPlanets,
    build_planet_family_groups,
)
from space_map_data.export.groups.planetary_systems_map import (
    build_planetary_systems_map,
    write_planetary_systems_map,
)
from space_map_data.export.groups.probe_targets import (
    LAGRANGE_ZONE_SLUGS,
    build_group_probes,
)
from space_map_data.export.groups.registry import (
    GROUP_BY_SLUG,
    ORGANIZATION_BUS_CHILDREN,
    Group,
    GroupCategory,
    GroupType,
)
from space_map_data.export.groups.sky_pages import build_sky_pages
from space_map_data.export.groups.small_body import (
    DISCOVERED_YEAR,
    _exported_sbdb_filter,
    build_small_body_group_stats,
    write_orbit_samples,
)
from space_map_data.export.groups.solar_system_map import (
    build_solar_system_map,
    write_solar_system_map,
)
from space_map_data.export.groups.star_family import build_star_family_groups
from space_map_data.export.groups.stats import GroupExtraStats
from space_map_data.export.groups.system_pages import build_system_pages
from space_map_data.export.names import Names, ObjectNames, entity_names
from space_map_data.export.notable import (
    NotableObject,
    craft_model_slugs,
    j2000_poles,
    shape_model_slugs,
    textured_object_ids,
)
from space_map_data.export.objects.body_mass import BodyMasses, load_body_masses
from space_map_data.export.objects.body_radius import BodyRadii, load_body_radii
from space_map_data.export.objects.fragments import build_comet_families
from space_map_data.export.objects.missions import build_probe_missions
from space_map_data.export.objects.stars import (
    PLANET_ID,
    PlanetObject,
    StarObject,
    available_extrasolar_objects,
)
from space_map_data.export.quantities import UnitConverter
from space_map_data.export.solar_planets import (
    planet_discovery_years,
    solar_planet_records,
)
from space_map_data.export.wikidata import WikidataEntityCache
from space_map_data.models.object.main import Object
from space_map_data.models.object.sbdb import SBDB
from space_map_data.utils.paths import EXPORT_DIR

logger = logging.getLogger(__name__)


@dataclass
class SplitCometGroups:
    """Dynamic group pages for parentless split-comet families."""

    groups: list[Group] = field(default_factory=list)
    member_counts: dict[str, int] = field(default_factory=dict)
    notable_members: dict[str, list[NotableObject]] = field(default_factory=dict)
    member_ids: dict[str, list[str]] = field(default_factory=dict)
    # The names of each page, as the fragments name their comet.
    names: dict[str, Names] = field(default_factory=dict)
    extra_stats: dict[str, GroupExtraStats] = field(default_factory=dict)


@dataclass
class MissionGroups:
    """Dynamic group pages for probe missions (primary + sibling craft)."""

    groups: list[Group] = field(default_factory=list)
    member_counts: dict[str, int] = field(default_factory=dict)
    notable_members: dict[str, list[NotableObject]] = field(default_factory=dict)
    primary_ids: dict[str, str] = field(default_factory=dict)
    # The names of each page, as its probes name their mission.
    names: dict[str, Names] = field(default_factory=dict)
    extra_stats: dict[str, GroupExtraStats] = field(default_factory=dict)


def _mission_groups(names: ObjectNames) -> MissionGroups:
    """One group page per probe mission, built from the probe registry.

    The mission's Wikidata QID (set on the primary as ``primary_qid``) drives
    the sidebar; members list the primary first, then its sibling craft. The
    ``primary_ids`` map gives each page a focus redirect to its primary probe.
    """
    out = MissionGroups()
    for mission in build_probe_missions(names):
        members = [mission.primary, *mission.members]
        out.groups.append(
            Group(
                slug=mission.slug,
                type=GroupType.MISSION,
                applies_to=GroupCategory.PROBE,
                wikidata_qid=mission.mission_qid,
            )
        )
        out.member_counts[mission.slug] = len(members)
        out.notable_members[mission.slug] = members
        out.primary_ids[mission.slug] = mission.primary_object_id
        out.names[mission.slug] = mission.names
        out.extra_stats[mission.slug] = GroupExtraStats(
            launch_year=mission.launch_year, mission_status=mission.status
        )
    logger.info("Mission group pages: %d", len(out.groups))
    return out


def _constellation_fallback_name(spec: ConstellationSpec) -> str:
    """Display name for a constellation with no Wikidata label (mirrors the
    group-bundle fallback): its TLE name prefix, else the prettified slug."""
    if isinstance(spec.prefix, str) and (p := spec.prefix.strip(" -_")):
        return p
    return spec.slug.replace("-", " ").title()


def _earth_zone_notable_members(
    earth_orbit_stats: EarthOrbitClassStats,
    wikidata_entities: WikidataEntityCache,
) -> dict[str, list[NotableObject]]:
    """Per-zone notable members: top sats merged with the constellations that
    call the zone home, re-ranked by Wikidata prominence so a prominent
    constellation (Starlink) rides alongside individual sats.

    A libration zone is left as it arrives. Its members are probes, which
    carry no sitelink count, so the ranking below would tie them all at zero
    and fall through to the id — replacing "latest arrival first" with the
    order the probe ids happen to sort in.
    """
    zone_constellations: dict[str, list[str]] = {}
    for const_slug, zone_slug in earth_orbit_stats.constellation_zone.items():
        zone_constellations.setdefault(zone_slug, []).append(const_slug)

    # A zone holds both sides of the population, so its strip draws from both
    # pools; the shared sitelinks sort below picks the top of the union.
    per_zone: dict[str, list[NotableObject]] = {}
    for pool in (
        earth_orbit_stats.notable_members,
        earth_orbit_stats.debris_notable_members,
    ):
        for zone_slug, members in pool.items():
            per_zone.setdefault(zone_slug, []).extend(members)

    out: dict[str, list[NotableObject]] = {}
    for zone_slug, sats in per_zone.items():
        if zone_slug in LAGRANGE_ZONE_SLUGS:
            out[zone_slug] = list(sats[:NOTABLE_MEMBER_COUNT])
            continue
        members = list(sats)
        for const_slug in zone_constellations.get(zone_slug, ()):
            spec = CONSTELLATION_BY_SLUG.get(
                const_slug.removeprefix(CONSTELLATION_SLUG_PREFIX)
            )
            if spec is None:
                continue
            wd = wikidata_entities.get_referenced(spec.wikidata_qid)
            members.append(
                NotableObject(
                    object_id="",
                    wikidata_qid=spec.wikidata_qid,
                    names=entity_names(wd, _constellation_fallback_name(spec)),
                    diameter_km=None,
                    date=None,
                    group_slug=const_slug,
                    sitelinks_count=len(wd["sitelinks"]) if wd else 0,
                )
            )
        members.sort(
            key=lambda m: (-(m.sitelinks_count or 0), m.group_slug or m.object_id)
        )
        out[zone_slug] = members[:NOTABLE_MEMBER_COUNT]
    return out


def _earth_category_notable(
    per_zone: dict[str, list[NotableObject]],
) -> list[NotableObject]:
    """Top individual objects across every earth orbit-class zone, for the
    Satellites and Debris category strips. Constellations have their own
    breakdown there, so only real objects count; one spanning zones is deduped
    on its best signal."""
    best: dict[str, NotableObject] = {}
    for members in per_zone.values():
        for member in members:
            if not member.object_id:
                continue
            prev = best.get(member.object_id)
            if prev is None or (member.sitelinks_count or 0) > (
                prev.sitelinks_count or 0
            ):
                best[member.object_id] = member
    return sorted(
        best.values(), key=lambda m: (-(m.sitelinks_count or 0), m.object_id)
    )[:NOTABLE_MEMBER_COUNT]


def _notable_rockets(
    families: Iterable[str], entities: WikidataEntityCache
) -> list[NotableObject]:
    """The best-known rocket families, for the Rockets category."""
    rockets = []
    for slug in families:
        group = GROUP_BY_SLUG[slug]
        entity = entities.get_referenced(group.wikidata_qid)
        labels = {lang: group_name(group, lang, entities) or slug for lang in LANGUAGES}
        rockets.append(
            NotableObject(
                object_id="",
                wikidata_qid=group.wikidata_qid,
                names=Names(labels[BASE_LOCALE], labels),
                diameter_km=None,
                date=None,
                group_slug=slug,
                sitelinks_count=len(entity["sitelinks"]) if entity else 0,
            )
        )
    rockets.sort(key=lambda r: (-(r.sitelinks_count or 0), r.group_slug))
    return rockets[:NOTABLE_MEMBER_COUNT]


def _split_comet_orbits(
    session: Session, member_ids: dict[str, list[str]]
) -> dict[str, GroupExtraStats]:
    """Discovery year + perihelion per family, from its fragments' SBDB rows.

    Fragments share the parent's orbit, so the smallest perihelion among them
    stands for the family. The discovery year is the earliest of any piece —
    the parent comet's own discovery, in practice.
    """
    all_ids = [oid for ids in member_ids.values() for oid in ids]
    rows = {
        object_id: (year, q)
        for object_id, year, q in session.query(SBDB.object_id, DISCOVERED_YEAR, SBDB.q)
        .join(Object, Object.id == SBDB.object_id)
        .filter(SBDB.object_id.in_(all_ids))
    }
    out: dict[str, GroupExtraStats] = {}
    for slug, ids in member_ids.items():
        years: list[int] = []
        perihelia: list[float] = []
        for object_id in ids:
            year, q = rows.get(object_id, (None, None))
            if year is not None:
                years.append(year)
            if q is not None:
                perihelia.append(q)
        out[slug] = GroupExtraStats(
            discovery_year=min(years) if years else None,
            perihelion_au=min(perihelia) if perihelia else None,
        )
    return out


def _split_comet_groups(session: Session, names: ObjectNames) -> SplitCometGroups:
    """One group page per parentless split-comet family (no intact body).

    Families with an intact parent get their fragment list on that body's
    object page instead. Members are restricted to exported fragments, so a
    family whose pieces are all unexported (Shoemaker-Levy 9 — all D-prefix)
    yields no page.
    """
    families = build_comet_families(session, names)
    exported = {
        object_id
        for (object_id,) in session.query(SBDB.object_id)
        .join(Object, Object.id == SBDB.object_id)
        .filter(*_exported_sbdb_filter())
        .all()
    }
    out = SplitCometGroups()
    skipped: list[str] = []
    member_ids: dict[str, list[str]] = {}
    for family in families.values():
        if family.parent_object_id is not None:
            continue
        members = [f for f in family.fragments if f.object_id in exported]
        if not members:
            skipped.append(family.parent_pdes)
            continue
        slug = family.page_id
        out.groups.append(
            Group(
                slug=slug,
                type=GroupType.SPLIT_COMET,
                applies_to=GroupCategory.SMALL_BODY,
                wikidata_qid=family.parent_qid,
            )
        )
        out.member_counts[slug] = len(members)
        out.notable_members[slug] = members
        out.names[slug] = family.names
        member_ids[slug] = [f.object_id for f in members]
    out.member_ids = member_ids
    out.extra_stats = _split_comet_orbits(session, member_ids)
    enriched = sum(1 for g in out.groups if g.wikidata_qid)
    logger.info(
        "Split-comet group pages: %d parentless families (%d with a Wikidata QID),"
        " %d skipped (no exported fragments): %s",
        len(out.groups),
        enriched,
        len(skipped),
        ", ".join(skipped) if skipped else "[]",
    )
    return out


def _gallery_subjects(session: Session, names: ObjectNames) -> dict[str, Names]:
    """Name every object that has a picture — the pool member shelves draw from.

    Naming the whole pool up front costs one query; the alternative is looking
    up each shelf's subject as it is built, once per collection it appears in.
    """
    rows = (
        session.query(Object)
        .options(joinedload(Object.satcat))
        .filter(Object.image_available.is_(True))
        .all()
    )
    return {obj.id: names.of(obj) for obj in rows}


def run_groups_tier(
    engine: Engine,
    out_dir: Path,
    wikidata_entities: WikidataEntityCache,
    radii: dict[int, dict],
    body_radii: BodyRadii,
    body_masses: BodyMasses,
    displacement_metadata: dict[str, dict] | None = None,
    model_metadata: dict[str, dict] | None = None,
    star_objects: list[StarObject] | None = None,
    planet_objects: list[PlanetObject] | None = None,
) -> dict[str, int]:
    """Build + write the groups tier; returns bucket counts for metadata.json.

    ``radii`` are the PCK ellipsoids of `load_radii`, which the Solar System
    map and the planet records read. ``body_radii`` and ``body_masses`` are the
    size and the mass of each member, as the object bundles have them.
    ``model_metadata`` arrives raw because a body's shape model keys off the
    bundle and a spacecraft's off ``Object.model_name``. ``star_objects`` and
    ``planet_objects`` are the entries of the served stars and planets, which
    the lists name as their pages do.
    """
    from space_map_data.export.systems import (
        load_nut_prec,
        load_nut_prec_angles,
        load_nut_prec_phase_degrees,
        load_orientation,
        load_planet_elements,
        load_ring_metadata,
        load_texture_metadata,
    )
    from space_map_data.utils.paths import DOWNLOAD_DIR

    # Poles for the lineup hero's true tilt — loaded here rather than widening
    # the orchestrator→tier interface for a tier-internal render detail.
    poles = j2000_poles(
        load_orientation(DOWNLOAD_DIR),
        load_nut_prec(DOWNLOAD_DIR),
        load_nut_prec_angles(DOWNLOAD_DIR),
        load_nut_prec_phase_degrees(DOWNLOAD_DIR),
    )
    # Horizons mean elements for the SBDB-less planets (minimap + moons chart).
    planet_elements = load_planet_elements(DOWNLOAD_DIR)
    model_slugs = shape_model_slugs(model_metadata or {})
    with Session(engine) as session:
        names = ObjectNames(
            wikidata_entities, session, star_objects or (), planet_objects or ()
        )
        craft_models = craft_model_slugs(session, model_metadata or {})
        gallery_subjects = _gallery_subjects(session, names)
        build = build_earth_groups_data(session, names)
        small_body_stats = build_small_body_group_stats(
            session, names, body_radii, poles
        )
        earth_orbit_stats = build_earth_orbit_classes(session, names)
        feature_types = build_feature_type_groups(session, names)
        sun = star_member(session, names, body_radii, body_masses, poles)
        build.membership[GroupType.EARTH_ORBIT_CLASS] = earth_orbit_stats.membership
        build.stats[GroupType.EARTH_ORBIT_CLASS] = earth_orbit_stats.satcat_stats

        extra_member_counts = dict(small_body_stats.member_counts)
        extra_member_counts.update(earth_orbit_stats.member_counts)
        # Counts the category builder needs to rank constellations + drop empty
        # zones: membership-backed groups plus the small-body/earth extras.
        all_counts = {
            slug: len(ids)
            for mem in build.membership.values()
            for slug, ids in mem.items()
        }
        all_counts.update(extra_member_counts)
        launch_vehicle_stats = build_launch_vehicle_stats(session)
        rocket_payloads = {
            slug: stats.payload_count for slug, stats in launch_vehicle_stats.items()
        }
        category_data = build_category_data(
            session,
            names,
            all_counts,
            feature_types.member_counts,
            small_body_stats.named_counts,
            small_body_stats.discovery_histograms,
            small_body_stats.largest_bodies,
            earth_orbit_stats,
            body_radii,
            body_masses,
            poles,
            wikidata_entities,
            planet_elements,
            craft_models,
            rocket_payloads,
        )
        split_comets = _split_comet_groups(session, names)
        payload_pages = build_payload_pages(session, names)
        launch_site_stats = build_launch_site_stats(load_gcat_places(session))
        rockets_page = build_rockets_page(
            session, launch_vehicle_stats, launch_site_stats
        )
        # A planet of another star has no Object row: its map is in the bundles.
        textures = load_texture_metadata(out_dir)
        textured_ids = textured_object_ids(session, textures) | {
            body_id for body_id in textures if PLANET_ID.match(body_id)
        }
        moon_discovery = build_moon_discovery(session)
        planet_years = planet_discovery_years(session)
        solar_system_map = build_solar_system_map(
            session,
            names,
            body_radii,
            radii,
            small_body_stats.orbit_samples,
            planet_elements,
        )
        planetary_systems_map = build_planetary_systems_map(
            session, body_radii, poles, load_ring_metadata(out_dir)
        )
    missions = _mission_groups(names)
    star_families = build_star_family_groups(star_objects or [], names, sun=sun)
    galaxy_families = build_galaxy_family_groups(star_objects or [], names)
    planet_families = build_planet_family_groups(
        names,
        SolarPlanets(
            category_data.notable_members.get(PLANETS_SLUG, []),
            solar_planet_records(radii, body_masses, planet_elements, planet_years),
        ),
    )
    nebula_families = build_nebula_family_groups(star_objects or [], names)
    planets_page = planet_families.planets
    system_pages = build_system_pages(
        star_objects or [],
        planet_families.hosts,
        names,
        host_years=planet_families.host_years,
    )
    sky_pages = build_sky_pages(star_objects or [], names)
    kind_pages = build_kind_pages(
        star_families.notable_members.get(STARS_SLUG, []), star_objects or [], names
    )
    kind_plots, kind_records = kind_pages.plots, kind_pages.records
    if planets_page is not None:
        kind_plots.add(PLANET_FILE, planets_page.plot, [PLANETS_SLUG])

    # Each constellation lists the buses its members fly, then the rockets that
    # launched them, most-used first; a chip counts within the constellation.
    constellation_children: dict[str, list[str]] = defaultdict(list)
    constellation_child_counts: dict[str, dict[str, int]] = defaultdict(dict)
    for per_slug in (build.constellation_bus_counts, build.constellation_rocket_counts):
        for c_slug, counts in per_slug.items():
            constellation_children[c_slug] += sorted(
                counts, key=lambda s: (-counts[s], s)
            )
            constellation_child_counts[c_slug] |= counts

    extra_member_counts.update(category_data.member_counts)
    extra_member_counts.update(split_comets.member_counts)
    extra_member_counts.update(missions.member_counts)
    extra_member_counts.update(feature_types.member_counts)
    extra_member_counts.update(star_families.member_counts)
    extra_member_counts.update(galaxy_families.member_counts)
    extra_member_counts.update(planet_families.member_counts)
    extra_member_counts.update(nebula_families.member_counts)
    extra_member_counts.update(system_pages.member_counts)
    extra_member_counts.update(sky_pages.member_counts)
    extra_named_counts = dict(small_body_stats.named_counts)
    extra_named_counts.update(category_data.named_counts)
    extra_notable_members = dict(small_body_stats.notable_members)
    extra_notable_members.update(category_data.notable_members)
    extra_notable_members.update(build.notable_members)
    extra_notable_members.update(split_comets.notable_members)
    extra_notable_members.update(missions.notable_members)
    extra_notable_members.update(feature_types.notable_members)
    extra_notable_members.update(star_families.notable_members)
    extra_notable_members.update(galaxy_families.notable_members)
    extra_notable_members.update(planet_families.notable_members)
    extra_notable_members.update(nebula_families.notable_members)
    extra_notable_members.update(system_pages.notable_members)
    extra_notable_members.update(sky_pages.notable_members)
    extra_notable_members.update(
        _earth_zone_notable_members(earth_orbit_stats, wikidata_entities)
    )
    for cat_slug, pool in (
        (SATELLITES_SLUG, earth_orbit_stats.notable_members),
        (DEBRIS_SLUG, earth_orbit_stats.debris_notable_members),
    ):
        if notable := _earth_category_notable(pool):
            extra_notable_members[cat_slug] = notable
    # Constellation → its dominant zone, so the group index can list each
    # constellation among its zone's members.
    constellation_orbit_classes = {
        const_slug: [zone_slug]
        for const_slug, zone_slug in earth_orbit_stats.constellation_zone.items()
    }
    # Category discovery charts ride the same per-slug path as small-body
    # classes; satellite launch charts need their own override since categories
    # carry no GroupSatcatStats.
    extra_histograms = dict(small_body_stats.discovery_histograms)
    extra_histograms.update(category_data.discovery_histograms)
    extra_histograms.update(planet_families.discovery_histograms)
    extra_histograms.update(system_pages.discovery_histograms)
    extra_histograms.update(kind_records.discovery_histograms)
    listed_discoveries = {
        **small_body_stats.listed_discoveries,
        **planet_families.listed_discoveries,
    }
    extra_largest_bodies = dict(small_body_stats.largest_bodies)
    extra_largest_bodies.update(category_data.largest_bodies)
    extra_pha_counts = dict(small_body_stats.pha_counts)
    extra_pha_counts.update(category_data.pha_counts)
    # Categories carry no membership, so their active/decayed roll-up joins the
    # per-type stats map the writer flattens.
    build.stats[GroupType.CATEGORY] = category_data.satcat_stats

    extra_stats: dict[str, GroupExtraStats] = {
        **category_data.extra_stats,
        **split_comets.extra_stats,
        **missions.extra_stats,
        **star_families.extra_stats,
        **galaxy_families.extra_stats,
        **planet_families.extra_stats,
        **nebula_families.extra_stats,
        **system_pages.extra_stats,
        **sky_pages.extra_stats,
    }
    for slug, charts in kind_pages.charts.items():
        extra_stats.setdefault(slug, GroupExtraStats()).value_charts = charts
    for slug, records in kind_records.records.items():
        extra_stats.setdefault(slug, GroupExtraStats()).records = records
    # The Planets page lists every planet. It also lists its Solar System
    # planets on their own, and the Solar System page's tile counts only those.
    extra_member_lists: dict[str, dict[str, list[NotableObject]]] = {}
    solar_planet_counts: dict[str, dict[str, int]] = {}
    if planets_page is not None:
        extra_member_counts[PLANETS_SLUG] = planets_page.member_count
        extra_notable_members[PLANETS_SLUG] = planets_page.notable_members
        extra_stats[PLANETS_SLUG] = replace(
            extra_stats.get(PLANETS_SLUG, GroupExtraStats()),
            **planets_page.stats.to_dict(),
        )
        extra_member_lists[PLANETS_SLUG] = {"solar_members": planets_page.solar_members}
        solar_planet_counts[SOLAR_SYSTEM_SLUG] = {
            PLANETS_SLUG: len(planets_page.solar_members)
        }
    # Every rocket page, as the Members tab lists them, also of one that never flew.
    extra_member_counts[ROCKETS_SLUG] = sum(
        g.type is GroupType.LAUNCH_VEHICLE for g in GROUP_BY_SLUG.values()
    )
    extra_notable_members[ROCKETS_SLUG] = _notable_rockets(
        rockets_page.families, wikidata_entities
    )
    extra_stats[ROCKETS_SLUG] = GroupExtraStats(active_count=rockets_page.active_count)
    for slug, payloads in payload_pages.notable.items():
        extra_member_lists[slug] = {"notable_payloads": payloads}
    for slug, n in payload_pages.counts.items():
        extra_stats.setdefault(slug, GroupExtraStats()).payload_page_count = n
    extra_member_lists[SPACECRAFT_SLUG] = {"craft_members": category_data.craft_members}
    for slug, keys in kind_plots.pages.items():
        extra_stats.setdefault(slug, GroupExtraStats()).scatter_plots = keys
    for slug, median in earth_orbit_stats.median_perigees.items():
        extra_stats.setdefault(slug, GroupExtraStats()).median_perigee_km = median
    for slug, moid in small_body_stats.median_moids.items():
        extra_stats.setdefault(slug, GroupExtraStats()).median_moid_au = moid
    # The Comets and Probes pages are lists of child groups; their own tally is
    # the one number the chips below don't add up to.
    extra_stats.setdefault(COMETS_SLUG, GroupExtraStats()).child_group_count = len(
        split_comets.groups
    )
    extra_stats.setdefault(PROBES_SLUG, GroupExtraStats()).child_group_count = len(
        missions.groups
    )
    # Same source as the page's launch chart, so the card's year is the year
    # the first bar sits on.
    extra_stats.setdefault(
        SPACECRAFT_SLUG, GroupExtraStats()
    ).craft_rockets = category_data.craft_rockets
    for slug in (PROBES_SLUG, SPACECRAFT_SLUG):
        if launches := category_data.launch_histograms.get(slug):
            extra_stats.setdefault(slug, GroupExtraStats()).launch_year = min(launches)

    group_probes = build_group_probes(
        session,
        names,
        {
            object_id: slug
            for slug, ids in split_comets.member_ids.items()
            for object_id in ids
        },
    )
    # The target labels ride the same body_names map the per-body charts fill.
    extra_chart_names = {
        slug: dict(chart_names)
        for slug, chart_names in category_data.chart_names.items()
    }
    for slug, target_names in group_probes.names.items():
        extra_chart_names.setdefault(slug, {}).update(target_names)
    if planets_page is not None:
        extra_chart_names.setdefault(PLANETS_SLUG, {}).update(planets_page.card_names)
    extra_chart_names.setdefault(STARS_SLUG, {}).update(star_families.card_names)
    for slug, card_names in system_pages.card_names.items():
        extra_chart_names.setdefault(slug, {}).update(card_names)
    for slug, card_names in kind_records.names.items():
        extra_chart_names.setdefault(slug, {}).update(card_names)
    for slug, listed in listed_discoveries.items():
        extra_chart_names.setdefault(slug, {}).update(
            {object_id: names for object_id, _, names in listed}
        )

    write_earth_membership(out_dir, build.membership)
    write_orbit_samples(out_dir, small_body_stats.orbit_samples)
    write_earth_orbit_samples(out_dir, earth_orbit_stats.orbit_samples)
    write_solar_system_map(out_dir, solar_system_map)
    write_planetary_systems_map(out_dir, planetary_systems_map)
    write_moon_discovery(out_dir, moon_discovery)
    write_kind_plots(out_dir, kind_plots.files)

    return write_group_bundles(
        out_dir,
        wikidata_entities,
        build.membership,
        build.stats,
        extra_member_counts=extra_member_counts,
        extra_histograms=extra_histograms,
        extra_launch_histograms=category_data.launch_histograms,
        extra_largest_bodies=extra_largest_bodies,
        extra_pha_counts=extra_pha_counts,
        extra_stats=extra_stats,
        gallery_subjects=gallery_subjects,
        extra_named_counts=extra_named_counts,
        extra_notable_members=extra_notable_members,
        extra_member_lists=extra_member_lists,
        extra_probes=group_probes.probes,
        extra_chart_rows=category_data.chart_rows,
        extra_chart_names=extra_chart_names,
        extra_primary_ids=missions.primary_ids,
        child_slugs_by_group={
            **category_data.children,
            ROCKETS_SLUG: list(rockets_page.families),
            **ORGANIZATION_BUS_CHILDREN,
            **constellation_children,
            **star_families.children,
            **galaxy_families.children,
            **planet_families.children,
            **nebula_families.children,
            **sky_pages.children,
        },
        child_counts_by_group={
            **constellation_child_counts,
            **solar_planet_counts,
            SPACECRAFT_SLUG: rocket_payloads,
            ROCKETS_SLUG: rockets_page.families,
        },
        extra_groups=(*split_comets.groups, *missions.groups),
        extra_group_names={
            **split_comets.names,
            **missions.names,
            **sky_constellation_names(wikidata_entities, sky_pages.page_labels),
            **sky_pages.names,
        },
        launch_vehicle_stats={
            **launch_vehicle_stats,
            ROCKETS_SLUG: rockets_page.total,
        },
        rockets_page=rockets_page,
        launch_site_stats=launch_site_stats,
        feature_type_stats=feature_types.stats,
        constellation_orbit_classes=constellation_orbit_classes,
        extra_constellation_counts=category_data.constellation_counts,
        displacement_metadata=displacement_metadata,
        model_slugs=model_slugs,
        craft_models=craft_models,
        textured_ids=textured_ids,
        extra_listed_discoveries={
            slug: [
                {"id": object_id, "name": names.name, "year": year}
                for object_id, year, names in listed
            ]
            for slug, listed in listed_discoveries.items()
        },
    )


def update_metadata_group_bundles(out_dir: Path, group_bundles: dict[str, int]) -> None:
    """Patch only ``group_bundles`` in metadata.json (for additive runs)."""
    path = out_dir / "metadata.json"
    metadata = orjson.loads(path.read_bytes()) if path.exists() else {}
    metadata["group_bundles"] = group_bundles
    path.write_bytes(orjson.dumps(metadata, option=orjson.OPT_INDENT_2))


def export_groups_only(engine: Engine) -> None:
    """Additive run: write groups + membership + patch metadata.json only."""
    from space_map_data.export.localization import write_group_messages
    from space_map_data.export.sitemap import available_planet_pages
    from space_map_data.export.systems import (
        TextureLayers,
        load_gms,
        load_model_metadata,
        load_radii,
    )
    from space_map_data.utils.paths import DOWNLOAD_DIR

    out_dir = EXPORT_DIR / "v1"
    if not out_dir.exists():
        raise SystemExit(f"Export dir {out_dir} missing — run a full export first.")
    wikidata_entities = WikidataEntityCache()
    units = UnitConverter(wikidata_entities)
    radii = load_radii(DOWNLOAD_DIR)
    with Session(engine) as session:
        body_radii = load_body_radii(
            session, radii.radii, radii.kernels, wikidata_entities, units
        )
        body_masses = load_body_masses(
            session, load_gms(DOWNLOAD_DIR), wikidata_entities, units
        )
    displacement_metadata = TextureLayers.load(out_dir).displacement
    star_objects, planet_objects = available_extrasolar_objects()
    group_bundles = run_groups_tier(
        engine,
        out_dir,
        wikidata_entities,
        radii.radii,
        body_radii,
        body_masses,
        displacement_metadata,
        load_model_metadata(out_dir),
        star_objects,
        available_planet_pages().served(planet_objects),
    )
    update_metadata_group_bundles(out_dir, group_bundles)
    write_group_messages(wikidata_entities)
    logger.info("Groups-only export complete (%d bundles)", group_bundles["global"])
