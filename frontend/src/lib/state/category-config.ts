/** Per-category-slug drawer presentation, so the slug knowledge lives in one
 *  table instead of a dozen scattered `slug === CAT_*` derivations. */

import {
	CAT_ASTRONOMICAL_OBJECTS,
	CAT_CONSTELLATIONS,
	CAT_NEBULAE,
	CAT_PLANETARY_SYSTEMS,
	CAT_STAR_SYSTEMS,
	CAT_STARS,
	CAT_GALAXIES,
	CAT_PLANETS,
	CAT_MOONS,
	CAT_DWARF_PLANETS,
	CAT_SOLAR_SYSTEM,
	CAT_SATELLITE_SYSTEMS,
	CAT_ASTEROIDS,
	CAT_COMETS,
	CAT_SATELLITES,
	CAT_DEBRIS,
	CAT_PROBES,
	CAT_ROCKETS,
	CAT_SPACECRAFT,
	CAT_STRUCTURE_ACTIVITY,
	CAT_SURFACE_FEATURES,
	CAT_RING_SYSTEMS,
	CAT_ATMOSPHERES,
	CAT_OCEANS,
	CAT_VOLCANISM,
	CAT_TECTONICS,
	CAT_MAGNETIC_FIELDS,
	CAT_TIDAL_HEATING,
	CAT_RADIATION,
	COMPACT_OBJECTS
} from '#lib/fetch/groups/registry.ts';
import type { Focusable } from '#lib/state/focusable.ts';
import type { DrawerTab } from '#lib/state/view.ts';

export interface CategoryConfig {
	/** Every star. It lists the best-known ones and charts the families. */
	stars: boolean;
	/** Every planet, with a tab for the Solar System's eight and one for the
	 *  exoplanets. */
	planets: boolean;
	/** The page's scatter plots (`KIND_PLOTS` keys). A page without them has
	 *  its bundle's `scatter_plots`. */
	plots: readonly string[];
	/** Spacecraft: the page samples Satellites, Space Debris and Probes, and
	 *  draws every craft and rocket in one lineup. */
	spacecraft: boolean;
	/** Rockets: one lineup of every rocket that has a model. */
	rockets: boolean;
	moons: boolean;
	dwarfPlanets: boolean;
	solarSystem: boolean;
	/** Members are the barycenter pages, named "<primary> system" off the
	 *  primary's label and shown as one map tile each. */
	satelliteSystems: boolean;
	/** Members are the ringed bodies, shown as tiles onto their Rings tab. */
	ringSystems: boolean;
	/** planets/moons/dwarf: the page draws its members as a sphere lineup, so
	 *  no member strip. */
	lineup: boolean;
	/** The overview shows every member, so the page has no members tab. The
	 *  dwarf lineup and the ring system tiles do this. Moons and planets show
	 *  only some members, so they keep the tab. */
	membersShownInFull: boolean;
	/** asteroids/comets: members route through the members tab, no overview strip. */
	smallBody: boolean;
	/** Opts the page into the sphere-lineup hero. Off by default: a row of
	 *  spheres is a picture of the *bodies*, which is only the subject on a page
	 *  that collects bodies — the ring systems page collects what orbits them.
	 *  The small-body zones and families opt in through `applies_to` instead,
	 *  since they have no entry here. */
	sphereLineup: boolean;
	/** Page cross-links its sibling collections. */
	crossRefs: boolean;
	/** The child pages show as tiles with their pictures. */
	childTiles: boolean;
	/** A Structure & Activity collection, and which property it is about. Its
	 *  overview lists every member drawn as that property — a cutaway, a limb —
	 *  rather than photographed, so there is no member strip and no members tab. */
	property: PropertyKind | null;
}

/** The Structure & Activity collections, by what their members carry. */
export type PropertyKind =
	| 'atmospheres'
	| 'oceans'
	| 'volcanism'
	| 'tectonics'
	| 'magnetic-fields'
	| 'tidal-heating'
	| 'radiation';

const NONE: CategoryConfig = {
	stars: false,
	planets: false,
	plots: [],
	spacecraft: false,
	rockets: false,
	moons: false,
	dwarfPlanets: false,
	solarSystem: false,
	satelliteSystems: false,
	ringSystems: false,
	lineup: false,
	membersShownInFull: false,
	smallBody: false,
	sphereLineup: false,
	crossRefs: false,
	childTiles: false,
	property: null
};

const BY_SLUG: Record<string, Partial<CategoryConfig>> = {
	[CAT_ASTRONOMICAL_OBJECTS]: { childTiles: true },
	// The root family of the compact objects stands for a category.
	[COMPACT_OBJECTS]: { childTiles: true },
	[CAT_STARS]: { stars: true, crossRefs: true, plots: ['star-hr'] },
	[CAT_GALAXIES]: { crossRefs: true },
	// The sibling links are the Solar System's, so they sit on its tab.
	[CAT_PLANETS]: {
		planets: true,
		lineup: true,
		plots: ['planet-mass-radius', 'planet-mass-axis']
	},
	[CAT_MOONS]: { moons: true, lineup: true, crossRefs: true },
	[CAT_RING_SYSTEMS]: { ringSystems: true, membersShownInFull: true },
	[CAT_DWARF_PLANETS]: {
		dwarfPlanets: true,
		lineup: true,
		membersShownInFull: true,
		crossRefs: true
	},
	[CAT_SOLAR_SYSTEM]: { solarSystem: true, crossRefs: true },
	[CAT_STAR_SYSTEMS]: { crossRefs: true, childTiles: true },
	[CAT_PLANETARY_SYSTEMS]: { crossRefs: true },
	[CAT_SATELLITE_SYSTEMS]: { satelliteSystems: true, membersShownInFull: true, crossRefs: true },
	[CAT_ASTEROIDS]: { smallBody: true, sphereLineup: true, crossRefs: true },
	[CAT_COMETS]: { smallBody: true, sphereLineup: true, crossRefs: true },
	[CAT_CONSTELLATIONS]: { crossRefs: true },
	[CAT_NEBULAE]: { crossRefs: true },
	[CAT_SATELLITES]: { crossRefs: true },
	[CAT_DEBRIS]: { crossRefs: true },
	[CAT_PROBES]: { crossRefs: true },
	[CAT_SPACECRAFT]: { spacecraft: true },
	[CAT_ROCKETS]: { rockets: true, crossRefs: true },
	[CAT_SURFACE_FEATURES]: { crossRefs: true },
	[CAT_STRUCTURE_ACTIVITY]: { crossRefs: true },
	// Every member is listed in the overview with its own drawing, so the tab
	// would repeat the page — the same reason the ring systems have none.
	[CAT_ATMOSPHERES]: { property: 'atmospheres', membersShownInFull: true },
	[CAT_OCEANS]: { property: 'oceans', membersShownInFull: true },
	[CAT_VOLCANISM]: { property: 'volcanism', membersShownInFull: true },
	[CAT_TECTONICS]: { property: 'tectonics', membersShownInFull: true },
	[CAT_MAGNETIC_FIELDS]: { property: 'magnetic-fields', membersShownInFull: true },
	[CAT_TIDAL_HEATING]: { property: 'tidal-heating', membersShownInFull: true },
	[CAT_RADIATION]: { property: 'radiation', membersShownInFull: true }
};

// Merged configs, cached per slug so a stable reference comes back each call: a
// fresh object would churn every `$derived` that reads it whenever the focusable
// identity changes (the 500ms date tick reassigns `view`), needlessly rebuilding
// the sphere lineup ~2×/s.
const CONFIG_BY_SLUG = new Map<string, CategoryConfig>(
	Object.entries(BY_SLUG).map(([slug, cfg]) => [slug, { ...NONE, ...cfg }])
);

/**
 * The interior shell each property page is about, drawn with a floor on its
 * thickness so a thin one still reads at tile size.
 *
 * Where each page's subject happens: the melt comes out of the mantle, the
 * dynamo runs in the core, and the tide is dissipated in the soft middle.
 * Atmospheres have no interior layer to lift — their members draw a limb.
 *
 * The chart and the per-member figure each page carries are keyed the same way,
 * beside the panel that renders them: `panels/overview/property-charts.ts` and
 * `group-figures.ts`. Components stay out of this module — the breadcrumb and
 * its test import it.
 */
export const PROPERTY_ACCENT: Record<PropertyKind, ReadonlySet<string> | undefined> = {
	atmospheres: undefined,
	oceans: new Set(['ocean']),
	volcanism: new Set(['mantle', 'asthenosphere', 'magma_ocean']),
	// Tectonics happens in the outer solid shell, whether that is rock or ice.
	tectonics: new Set(['crust', 'oceanic_crust', 'ice_shell']),
	'magnetic-fields': new Set(['core', 'outer_core', 'inner_core', 'metallic_hydrogen']),
	'tidal-heating': new Set(['mantle', 'ocean']),
	// The dose is taken on the outside, so the shell that takes it is the same
	// one tectonics lifts — rock or ice, whichever the body ends in.
	radiation: new Set(['crust', 'oceanic_crust', 'ice_shell'])
};

export function categoryConfig(focusable: Focusable): CategoryConfig {
	if (focusable.kind !== 'group') return NONE;
	return CONFIG_BY_SLUG.get(focusable.slug) ?? NONE;
}

/** The tab that holds the Solar System's members of a page. A link from the
 *  Solar System, or from one of its bodies, opens the page there. */
export function solarSystemTab(slug: string): Exclude<DrawerTab, 'overview'> | undefined {
	return CONFIG_BY_SLUG.get(slug)?.planets ? 'solar-system' : undefined;
}

/**
 * The Structure & Activity collections, read off the table above rather than
 * listed again — a second list is one a new page gets left out of. Both the
 * breadcrumb (which climbs these to the meta node instead of the Solar System
 * root) and its test went stale that way, and the page they both missed
 * breadcrumbed past its own parent.
 */
export const PROPERTY_COLLECTION_SLUGS: readonly string[] = [...CONFIG_BY_SLUG]
	.filter(([, cfg]) => cfg.property != null)
	.map(([slug]) => slug);

export function isPropertyCollection(slug: string): boolean {
	return CONFIG_BY_SLUG.get(slug)?.property != null;
}
