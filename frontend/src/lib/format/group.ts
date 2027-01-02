import * as m from '#lib/paraglide/messages.js';
import {
	CAT_ASTEROIDS,
	CAT_ASTRONOMICAL_OBJECTS,
	CAT_ATMOSPHERES,
	CAT_COMETS,
	CAT_GALAXIES,
	CAT_DEBRIS,
	CAT_DWARF_PLANETS,
	CAT_MAGNETIC_FIELDS,
	CAT_MOONS,
	CAT_OCEANS,
	CAT_PLANETS,
	CAT_STARS,
	CAT_CONSTELLATIONS,
	CAT_NEBULAE,
	CAT_PLANETARY_SYSTEMS,
	CAT_STAR_SYSTEMS,
	CAT_PROBES,
	CAT_ROCKETS,
	CAT_SPACECRAFT,
	CAT_RADIATION,
	CAT_RING_SYSTEMS,
	CAT_SATELLITES,
	CAT_SATELLITE_SYSTEMS,
	CAT_SOLAR_SYSTEM,
	CAT_STRUCTURE_ACTIVITY,
	CAT_SURFACE_FEATURES,
	CAT_TECTONICS,
	CAT_TIDAL_HEATING,
	CAT_VOLCANISM,
	CATEGORY_SLUG_PREFIX,
	COMPACT_OBJECTS,
	COMPACT_ROOT,
	type GroupType,
	type OrganizationRole,
	type SatelliteCategory
} from '#lib/fetch/groups/registry.ts';

/** Singular and plural label per group type. `one` sometimes points at an
 *  object-detail field/link key instead of a `group_type_*` one, so badge and
 *  detail row cannot drift apart. The count sits in its own column, so `many`
 *  is an invariant plural. */
const GROUP_TYPE_NAME: Record<LabelType, { one: () => string; many: () => string }> = {
	constellation: { one: m.group_type_constellation, many: m.group_type_plural_constellation },
	launch_vehicle: { one: m.launch_vehicle, many: m.group_type_plural_launch_vehicle },
	organization: { one: m.group_type_organization, many: m.group_type_plural_organization },
	launch_site: { one: m.launch_site, many: m.group_type_plural_launch_site },
	bus: { one: m.group_type_bus, many: m.group_type_plural_bus },
	country: { one: m.group_label_country, many: m.group_type_plural_country },
	orbit_class: { one: m.orbit_class, many: m.group_type_plural_orbit_class },
	earth_orbit_class: {
		one: m.group_type_earth_orbit_class,
		many: m.group_type_plural_earth_orbit_class
	},
	small_body_flag: { one: m.group_type_small_body_flag, many: m.group_type_plural_small_body_flag },
	category: { one: m.group_type_category, many: m.group_type_plural_category },
	split_comet: { one: m.group_type_split_comet, many: m.group_type_plural_split_comet },
	mission: { one: m.mission, many: m.group_type_plural_mission },
	feature_type: { one: m.group_type_feature_type, many: m.group_type_plural_feature_type },
	star_family: { one: m.group_type_star_family, many: m.group_type_plural_star_family },
	compact_family: {
		one: m.group_type_compact_family,
		many: m.group_type_plural_compact_family
	},
	planet_family: { one: m.group_type_planet_family, many: m.group_type_plural_planet_family },
	galaxy_family: { one: m.group_type_galaxy_family, many: m.group_type_plural_galaxy_family },
	nebula_family: { one: m.group_type_nebula_family, many: m.group_type_plural_nebula_family },
	sky_constellation: { one: m.star_constellation, many: m.group_type_plural_sky_constellation },
	sky_culture: { one: m.layers_sky_culture, many: m.group_type_plural_sky_culture }
};

/** A group type as its labels name it. The compact-object tree's families
 *  are star families in the export, with `star-` pages. */
export type LabelType = GroupType | 'compact_family';

/** The label type of a group, from its type and family tree. */
export function labelType(group: { type: GroupType; family_tree?: string }): LabelType {
	return group.family_tree === COMPACT_ROOT ? 'compact_family' : group.type;
}

/** A group's badge. The `slug` of a category page gives the category badge.
 *  A type from a newer export has no label and shows as it is. */
export function groupTypeLabel(type: LabelType, slug = ''): string {
	return GROUP_TYPE_NAME[isCategoryPage(slug) ? 'category' : type]?.one() ?? type;
}

/** For headers over a list of groups ("Constellations", "Launch sites"). */
export function groupTypeLabelPlural(type: LabelType): string {
	return GROUP_TYPE_NAME[type]?.many() ?? type;
}

/** Where the Collections filter names a type its own way. Satellite
 *  constellations are two rows there, and a star constellation is a figure. */
const COLLECTION_TYPE_NAME: Record<string, () => string> = {
	fleet: m.group_type_plural_fleet,
	breakup_cloud: m.group_type_plural_breakup_cloud,
	sky_constellation: m.group_stat_figures
};

/** A value of the Collections filter. */
export function collectionTypeLabel(type: string): string {
	return COLLECTION_TYPE_NAME[type]?.() ?? groupTypeLabelPlural(type as GroupType);
}

/** Badge label for an organization's operator/manufacturer role tag. */
export function organizationRoleLabel(role: OrganizationRole): string {
	return role === 'operator' ? m.group_type_operator() : m.group_type_manufacturer();
}

/** Group-badge wording, shorter than the `category_*` object-chip namespace. */
const SATELLITE_CATEGORY_NAME: Record<SatelliteCategory, () => string> = {
	'disaster-sar': m.satellite_category_disaster_sar,
	weather: m.satellite_category_weather,
	observation: m.satellite_category_observation,
	communications: m.satellite_category_communications,
	navigation: m.satellite_category_navigation,
	science: m.satellite_category_science,
	military: m.satellite_category_military,
	debris: m.satellite_category_debris,
	station: m.satellite_category_station,
	manned_capsule: m.satellite_category_manned_capsule,
	unmanned_cargo: m.satellite_category_unmanned_cargo,
	space_tug: m.satellite_category_space_tug,
	rocket: m.satellite_category_rocket,
	upper_stage: m.satellite_category_upper_stage,
	miscellaneous: m.satellite_category_miscellaneous
};

export function satelliteCategoryLabel(cat: SatelliteCategory): string {
	return SATELLITE_CATEGORY_NAME[cat]();
}

/** Plural category headers, not the singular Wikidata label. */
const CATEGORY_NAME: Record<string, () => string> = {
	[CAT_ASTRONOMICAL_OBJECTS]: m.category_name_astronomical_objects,
	[CAT_SOLAR_SYSTEM]: m.category_name_solar_system,
	[CAT_SATELLITE_SYSTEMS]: m.category_name_satellite_systems,
	[CAT_STARS]: m.category_name_stars,
	[CAT_GALAXIES]: m.category_name_galaxies,
	[CAT_STAR_SYSTEMS]: m.category_name_star_systems,
	[CAT_PLANETARY_SYSTEMS]: m.category_name_planetary_systems,
	[CAT_CONSTELLATIONS]: m.layers_constellations,
	[COMPACT_OBJECTS]: m.category_name_compact_objects,
	[CAT_NEBULAE]: m.category_name_nebulae,
	[CAT_PLANETS]: m.category_name_planets,
	[CAT_DWARF_PLANETS]: m.category_name_dwarf_planets,
	[CAT_MOONS]: m.category_name_moons,
	[CAT_RING_SYSTEMS]: m.category_name_ring_systems,
	[CAT_ASTEROIDS]: m.category_name_asteroids,
	[CAT_COMETS]: m.category_name_comets,
	[CAT_SATELLITES]: m.category_name_satellites,
	[CAT_DEBRIS]: m.category_name_debris,
	[CAT_PROBES]: m.category_name_probes,
	[CAT_SPACECRAFT]: m.category_name_spacecraft,
	[CAT_ROCKETS]: m.category_name_rockets,
	[CAT_SURFACE_FEATURES]: m.category_name_surface_features,
	[CAT_STRUCTURE_ACTIVITY]: m.category_name_structure_activity,
	[CAT_ATMOSPHERES]: m.category_name_atmospheres,
	[CAT_OCEANS]: m.category_name_oceans,
	[CAT_VOLCANISM]: m.category_name_volcanism,
	[CAT_TECTONICS]: m.category_name_tectonics,
	[CAT_MAGNETIC_FIELDS]: m.category_name_magnetic_fields,
	[CAT_TIDAL_HEATING]: m.category_name_tidal_heating,
	[CAT_RADIATION]: m.category_name_radiation
};

/** A page with a category's name and badge: a `cat-` page, or the compact
 *  root, which stands for one. */
export function isCategoryPage(slug: string): boolean {
	return slug.startsWith(CATEGORY_SLUG_PREFIX) || slug === COMPACT_OBJECTS;
}

/** The plural name of a category page. The raw slug if unknown. */
export function categoryLabel(slug: string): string {
	return CATEGORY_NAME[slug]?.() ?? slug;
}

const messages = m as unknown as Record<string, (() => string) | undefined>;

/** The `group_name_<slug>` message that the export writes, if it has. */
export function groupNameMessage(slug: string): string | undefined {
	return messages[`group_name_${slug}`]?.();
}

/** A family's name, or the slug before the export writes it. The parent of a
 *  top family is its category page. */
export function familyLabel(slug: string): string {
	if (isCategoryPage(slug)) return categoryLabel(slug);
	return groupNameMessage(slug) ?? slug;
}
