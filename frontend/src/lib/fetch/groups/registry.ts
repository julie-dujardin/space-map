/**
 * Group registry loader: small JSON index of every known group, fetched once
 * on demand. Lets routing validate `/g/<slug>` URLs and powers listings
 * without paying for the per-group detail bundle.
 */

import { dataBase } from '#lib/fetch/data-base.ts';
import { fetchWithTimeout } from '#lib/fetch/fetch-timeout.ts';

export type GroupType =
	| 'constellation'
	| 'launch_vehicle'
	| 'organization'
	| 'launch_site'
	| 'bus'
	| 'country'
	| 'orbit_class'
	| 'small_body_flag'
	| 'earth_orbit_class'
	| 'category'
	| 'split_comet'
	| 'mission'
	| 'feature_type'
	| 'star_family'
	| 'planet_family'
	| 'galaxy_family'
	| 'nebula_family'
	| 'sky_constellation'
	| 'sky_culture';

/** An organization's role tags, surfaced as badges on its /g/org-<slug> page. */
export type OrganizationRole = 'operator' | 'manufacturer';
export type GroupCategory =
	| 'earth_sat'
	| 'small_body'
	| 'category'
	| 'probe'
	| 'surface_feature'
	| 'star'
	| 'planet'
	| 'galaxy'
	| 'nebula';

/** Mirrors ``CONSTELLATION_SLUG_PREFIX`` in
 *  ``data/constants/earth_sats/constellations.py``. */
export const CONSTELLATION_SLUG_PREFIX = 'const-';

/** Mirrors ``LAUNCH_VEHICLE_SLUG_PREFIX`` in
 *  ``data/constants/earth_sats/launch_vehicles.py``. */
export const LAUNCH_VEHICLE_SLUG_PREFIX = 'lv-';

/** Mirrors ``CLASS_SLUG_PREFIX`` in ``data/export/groups/registry.py``. */
export const CLASS_SLUG_PREFIX = 'class-';

/** Mirrors ``FAMILY_GROUP_SLUG_PREFIX`` in ``data/constants/comet_fragments.py``. */
export const COMET_FAMILY_SLUG_PREFIX = 'comet-family-';

/** Mirrors ``MISSION_SLUG_PREFIX`` in ``data/export/objects/missions.py``. */
export const MISSION_SLUG_PREFIX = 'mission-';

/** Mirrors ``SMALL_BODY_FLAG_SLUG_PREFIX`` in ``data/export/groups/registry.py``. */
export const SMALL_BODY_FLAG_SLUG_PREFIX = 'flag-';

/** Mirrors ``FEATURE_TYPE_SLUG_PREFIX`` in
 *  ``data/constants/nomenclature/feature_types.py``. */
export const FEATURE_TYPE_SLUG_PREFIX = 'ft-';
export const FT_OBSERVATORY = 'ft-observatory';
export const FT_TELESCOPE = 'ft-telescope';

/** Mirrors ``FAMILY_SLUG_PREFIX`` in ``data/constants/stars/families.py``. */
export const STAR_FAMILY_SLUG_PREFIX = 'star-';

/** Mirrors ``COMPACT_ROOT`` in ``data/constants/stars/families.py``: the root
 *  family of the compact objects, which has a page. */
export const COMPACT_ROOT = 'compact-object';
export const COMPACT_OBJECTS = `${STAR_FAMILY_SLUG_PREFIX}${COMPACT_ROOT}`;

/** Mirrors ``FAMILY_SLUG_PREFIX`` in ``data/constants/planets/families.py``. */
export const PLANET_FAMILY_SLUG_PREFIX = 'planet-';

/** Mirrors ``FAMILY_SLUG_PREFIX`` in ``data/constants/galaxies/families.py``. */
export const GALAXY_FAMILY_SLUG_PREFIX = 'galaxy-';

/** Mirrors ``FAMILY_SLUG_PREFIX`` in ``data/constants/nebulae/families.py``. */
export const NEBULA_FAMILY_SLUG_PREFIX = 'nebula-';

/** Mirrors ``SKY_CONSTELLATION_SLUG_PREFIX`` in
 *  ``data/constants/stars/constellations.py``. */
export const SKY_CONSTELLATION_SLUG_PREFIX = 'sky-';

/** Mirrors ``SKY_CULTURE_SLUG_PREFIX`` in
 *  ``data/constants/stars/cultures.py``. */
export const SKY_CULTURE_SLUG_PREFIX = 'culture-';

/** What keys a figure's page where a group's slug keys a group's. A `sky-` key
 *  has no URL, and many figures read it. */
export function figureKey(slug: string, figure: string): string {
	return `figure-${slug}/${figure}`;
}

const FAMILY_SLUG_PREFIXES = [
	STAR_FAMILY_SLUG_PREFIX,
	PLANET_FAMILY_SLUG_PREFIX,
	GALAXY_FAMILY_SLUG_PREFIX,
	NEBULA_FAMILY_SLUG_PREFIX
];

/** A star, planet, galaxy or nebula family page. */
export function isFamilySlug(slug: string): boolean {
	return FAMILY_SLUG_PREFIXES.some((prefix) => slug.startsWith(prefix));
}

/** Mirrors ``CATEGORY_SLUG_PREFIX`` in ``data/constants/categories.py``. */
export const CATEGORY_SLUG_PREFIX = 'cat-';
export const CAT_ASTRONOMICAL_OBJECTS = `${CATEGORY_SLUG_PREFIX}astronomical-objects`;
export const CAT_SOLAR_SYSTEM = `${CATEGORY_SLUG_PREFIX}solar-system`;
export const CAT_SATELLITE_SYSTEMS = `${CATEGORY_SLUG_PREFIX}satellite-systems`;
export const CAT_STARS = `${CATEGORY_SLUG_PREFIX}stars`;
export const CAT_GALAXIES = `${CATEGORY_SLUG_PREFIX}galaxies`;
export const CAT_STAR_SYSTEMS = `${CATEGORY_SLUG_PREFIX}star-systems`;
export const CAT_PLANETARY_SYSTEMS = `${CATEGORY_SLUG_PREFIX}planetary-systems`;
export const CAT_CONSTELLATIONS = `${CATEGORY_SLUG_PREFIX}constellations`;
export const CAT_NEBULAE = `${CATEGORY_SLUG_PREFIX}nebulae`;
export const CAT_PLANETS = `${CATEGORY_SLUG_PREFIX}planets`;
export const CAT_DWARF_PLANETS = `${CATEGORY_SLUG_PREFIX}dwarf-planets`;
export const CAT_MOONS = `${CATEGORY_SLUG_PREFIX}moons`;
export const CAT_RING_SYSTEMS = `${CATEGORY_SLUG_PREFIX}ring-systems`;
export const CAT_ASTEROIDS = `${CATEGORY_SLUG_PREFIX}asteroids`;
export const CAT_COMETS = `${CATEGORY_SLUG_PREFIX}comets`;
export const CAT_SATELLITES = `${CATEGORY_SLUG_PREFIX}satellites`;
export const CAT_DEBRIS = `${CATEGORY_SLUG_PREFIX}debris`;
export const CAT_PROBES = `${CATEGORY_SLUG_PREFIX}probes`;
export const CAT_ROCKETS = `${CATEGORY_SLUG_PREFIX}rockets`;
export const CAT_SPACECRAFT = `${CATEGORY_SLUG_PREFIX}spacecraft`;
export const CAT_SURFACE_FEATURES = `${CATEGORY_SLUG_PREFIX}surface-features`;
export const CAT_STRUCTURE_ACTIVITY = `${CATEGORY_SLUG_PREFIX}structure-activity`;
export const CAT_ATMOSPHERES = `${CATEGORY_SLUG_PREFIX}atmospheres`;
export const CAT_OCEANS = `${CATEGORY_SLUG_PREFIX}oceans`;
export const CAT_VOLCANISM = `${CATEGORY_SLUG_PREFIX}volcanism`;
export const CAT_TECTONICS = `${CATEGORY_SLUG_PREFIX}tectonics`;
export const CAT_MAGNETIC_FIELDS = `${CATEGORY_SLUG_PREFIX}magnetic-fields`;
export const CAT_TIDAL_HEATING = `${CATEGORY_SLUG_PREFIX}tidal-heating`;
export const CAT_RADIATION = `${CATEGORY_SLUG_PREFIX}radiation`;

/** Slug suffix → flag bit mask. Mirrors `ELEMENTS_FLAG_*` in
 *  `#lib/fetch/position/elements/parse.ts`. */
export const SMALL_BODY_FLAG_MASK = {
	neo: 0x01,
	pha: 0x02
} as const satisfies Record<string, number>;

export type SmallBodyFlagName = keyof typeof SMALL_BODY_FLAG_MASK;

/** SBDB orbit-class names that are comets; every other class is an asteroid.
 *  Mirrors COMET_ORBIT_CLASSES in data/constants/categories.py. */
export const COMET_CLASS_NAMES: ReadonlySet<string> = new Set([
	'ETc',
	'JFc',
	'JFC',
	'CTc',
	'HTC',
	'PAR',
	'HYP',
	'COM'
]);

export type SmallBodyCategory = 'asteroid' | 'comet';

/** Bucket an SBDB orbit-class name into the asteroid or comet category. */
export function smallBodyCategory(className: string): SmallBodyCategory {
	return COMET_CLASS_NAMES.has(className) ? 'comet' : 'asteroid';
}

/** Active small-body group filter. `class` hides non-matching zones; `category`
 *  hides every zone outside the asteroid/comet bucket (the Asteroids/Comets
 *  category pages); `flag` keeps zones visible and masks per-point via the orbit
 *  worker's `requiredFlags`. `n` is the index's total so emphasis ramps without
 *  a refetch. */
export type SmallBodyFilter =
	| { kind: 'class'; className: string }
	| { kind: 'category'; category: SmallBodyCategory }
	| { kind: 'flag'; flag: SmallBodyFlagName; mask: number; n: number };

export function smallBodyFiltersEqual(
	a: SmallBodyFilter | null,
	b: SmallBodyFilter | null
): boolean {
	if (a === b) return true;
	if (a === null || b === null) return false;
	if (a.kind !== b.kind) return false;
	if (a.kind === 'class' && b.kind === 'class') return a.className === b.className;
	if (a.kind === 'category' && b.kind === 'category') return a.category === b.category;
	if (a.kind === 'flag' && b.kind === 'flag') return a.flag === b.flag;
	return false;
}

/** Mirrors ``SatelliteCategory`` in ``data/constants/earth_sats/constellations.py``. */
export type SatelliteCategory =
	| 'disaster-sar'
	| 'weather'
	| 'observation'
	| 'communications'
	| 'navigation'
	| 'science'
	| 'military'
	| 'debris'
	| 'station'
	| 'manned_capsule'
	| 'unmanned_cargo'
	| 'space_tug'
	| 'rocket'
	| 'upper_stage'
	| 'miscellaneous';

export interface GroupIndexEntry {
	type: GroupType;
	applies_to: GroupCategory;
	/** Member count baked at export time. */
	n: number;
	/** Feature-type groups only: the code of the type ("AA", "L1"). */
	code?: string;
}

export type GroupIndex = Record<string, GroupIndexEntry>;

let pending: Promise<GroupIndex> | null = null;

/** Type code ↔ ft- slug, resolved from the group index so the table
 *  lives in one place (the export) rather than being mirrored here. */
export async function featureTypeCode(slug: string): Promise<string | undefined> {
	return (await fetchGroupIndex())[slug]?.code;
}

export async function featureTypeSlug(code: string): Promise<string | undefined> {
	const index = await fetchGroupIndex();
	for (const [slug, entry] of Object.entries(index)) {
		if (entry.code === code) return slug;
	}
	return undefined;
}

export function fetchGroupIndex(): Promise<GroupIndex> {
	if (pending) return pending;
	const p = fetchWithTimeout(`${dataBase()}/v1/groups/__index__.json`).then((r) => {
		if (!r.ok) throw new Error(`Failed to fetch group index: ${r.status}`);
		return r.json() as Promise<GroupIndex>;
	});
	pending = p;
	// Evict on rejection so a transient failure doesn't poison group routing.
	p.catch(() => {
		if (pending === p) pending = null;
	});
	return pending;
}
