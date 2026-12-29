/** One-level "parent" crumb for the drawer header. A page keeps its type on the
 *  way up: a place climbs to a place, a category or group to its parent category,
 *  and cross-ref tiles link the two. Spacecraft are kinds, not places: their
 *  position changes with time, and a crumb should not. The Solar System, a
 *  star system and a lone star climb to the galaxy that holds the Sun, where
 *  the export names one. Several roots have no crumb at all. */

import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { localizeLink, type ObjectDetailData } from '#lib/fetch/objects/object-data.ts';
import type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import { localName } from '#lib/format/name.ts';
import type { GlobalGroupData } from '#lib/fetch/groups/details.ts';
import { ObjectType } from '#lib/types/objects.ts';
import { dominantPlanetId } from '#lib/constants.ts';
import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { isPlace } from '#lib/fetch/extrasolar/lookup.ts';
import { systemRoot } from '#lib/fetch/extrasolar/systems.ts';
import {
	CATEGORY_SLUG_PREFIX,
	CAT_ASTEROIDS,
	CAT_ASTRONOMICAL_OBJECTS,
	CAT_GALAXIES,
	CAT_COMETS,
	CAT_DEBRIS,
	CAT_DWARF_PLANETS,
	CAT_MOONS,
	CAT_NEBULAE,
	CAT_RING_SYSTEMS,
	CAT_STRUCTURE_ACTIVITY,
	CAT_PLANETS,
	CAT_PLANETARY_SYSTEMS,
	CAT_PROBES,
	CAT_SATELLITES,
	CAT_SOLAR_SYSTEM,
	CAT_SATELLITE_SYSTEMS,
	CAT_SPACECRAFT,
	CAT_STARS,
	CAT_STAR_SYSTEMS,
	CLASS_SLUG_PREFIX,
	COMPACT_OBJECTS,
	COMET_FAMILY_SLUG_PREFIX,
	CAT_SURFACE_FEATURES,
	FEATURE_TYPE_SLUG_PREFIX,
	isFamilySlug,
	SKY_CULTURE_SLUG_PREFIX
} from '#lib/fetch/groups/registry.ts';
import { categoryLabel, familyLabel } from '#lib/format/group.ts';
import { classifyEarthOrbit, classNameFromSlug, orbitClassLabel } from '#lib/charts/orbit-zones.ts';
import { isPropertyCollection } from './category-config';
import type { Focusable } from './focusable';
import { urlTypeFromId } from './url';
import { UrlType, type DrawerTab } from './view';

/** The category above a category, or above the root family of the compact
 *  objects. A category not listed here is a root. */
const PARENT_CATEGORY: Record<string, string> = {
	[CAT_PLANETARY_SYSTEMS]: CAT_ASTRONOMICAL_OBJECTS,
	[CAT_STARS]: CAT_ASTRONOMICAL_OBJECTS,
	[CAT_STAR_SYSTEMS]: CAT_ASTRONOMICAL_OBJECTS,
	[COMPACT_OBJECTS]: CAT_ASTRONOMICAL_OBJECTS,
	[CAT_GALAXIES]: CAT_ASTRONOMICAL_OBJECTS,
	[CAT_NEBULAE]: CAT_ASTRONOMICAL_OBJECTS,
	[CAT_PLANETS]: CAT_PLANETARY_SYSTEMS,
	[CAT_DWARF_PLANETS]: CAT_PLANETARY_SYSTEMS,
	[CAT_ASTEROIDS]: CAT_PLANETARY_SYSTEMS,
	[CAT_COMETS]: CAT_PLANETARY_SYSTEMS,
	[CAT_SATELLITE_SYSTEMS]: CAT_PLANETARY_SYSTEMS,
	[CAT_MOONS]: CAT_SATELLITE_SYSTEMS,
	[CAT_RING_SYSTEMS]: CAT_SATELLITE_SYSTEMS,
	[CAT_SATELLITES]: CAT_SPACECRAFT,
	[CAT_DEBRIS]: CAT_SPACECRAFT,
	[CAT_PROBES]: CAT_SPACECRAFT
};

/** A moon's host page: the planet for a planet's moon (not the barycenter),
 *  else the host body (the asteroid an asteroid moon orbits). The moon's
 *  bundle names it; the resident body with that id names it while the bundle
 *  loads, so the label and the link name one page. A host culled from the
 *  scene keeps its link, so the crumb does not blink out. */
export function moonHost(
	ctx: ContextManager | undefined,
	parentId: string,
	detail: ObjectDetailData | null
): { id: string; name: string | undefined } {
	const id = dominantPlanetId(parentId) ?? parentId;
	return {
		id,
		name:
			detail?.localized?.parent_name ??
			detail?.global?.parent_name ??
			ctx?.getBody(id)?.data.name ??
			undefined
	};
}

export type CrumbTarget =
	| {
			kind: 'focus';
			id: string;
			name: string;
			moveCamera?: boolean;
			/** The page opens over the view: the camera stays where it is. */
			keepView?: boolean;
			tab?: Exclude<DrawerTab, 'overview'>;
	  }
	| { kind: 'group'; slug: string; name: string }
	| { kind: 'feature'; bodyId: string; featureId: FeatureId; name: string }
	// Stays on this object and only changes tab — what a tab promoted out of the
	// bar puts in the crumb slot to get back to the object it belongs to.
	| { kind: 'tab'; tab: DrawerTab }
	// Stays on this trip and only puts the trajectory being read back on the list
	// it was chosen from — the planner's own step back, in the slot the object
	// drawer uses for its parent.
	| { kind: 'trip' }
	// A site page outside the map, left to the router: the planner's parent is
	// the Δv map, not a body.
	| { kind: 'page'; href: string };

export interface Crumb {
	label: string;
	target: CrumbTarget;
}

function classGroup(className: string): Crumb {
	const label = orbitClassLabel(className);
	return {
		label,
		target: { kind: 'group', slug: `${CLASS_SLUG_PREFIX}${className}`, name: label }
	};
}

function categoryCrumb(slug: string): Crumb {
	const label = categoryLabel(slug);
	return { label, target: { kind: 'group', slug, name: label } };
}

/** The observatory that a telescope stands at. */
export interface SitePage {
	featureId: FeatureId;
	name: string;
}

/** The page of a galaxy, by its name in the reader's language. */
export interface GalaxyPage {
	id: number;
	name: string;
}

/** A place by the name it shows and the name its URL carries. */
export interface PlacePage extends GalaxyPage {
	urlName: string;
	/** The galaxy that holds the Sun. */
	home: boolean;
}

/** The view is inside the galaxy, so its page opens with no camera move. */
function galaxyCrumb(galaxy: GalaxyPage | null): Crumb | null {
	if (!galaxy) return null;
	const { id, name } = galaxy;
	return {
		label: name,
		target: { kind: 'focus', id: extrasolarObjectId(id), name, keepView: true }
	};
}

/** `homeGalaxy` is the galaxy that holds the Sun; null where the export names
 *  none. `place` is the record's Metadata `parent` with its name, null while
 *  the name loads. `site` is the observatory of a telescope, null for a feature
 *  at none. */
export function parentCrumb(
	focusable: Focusable,
	ctx: ContextManager | undefined,
	detail: ObjectDetailData | null,
	groupGlobal: GlobalGroupData | null,
	starSystem: { id: number; name: string } | null = null,
	parentGroupName?: string,
	homeGalaxy: GalaxyPage | null = null,
	place: PlacePage | null = null,
	site: SitePage | 'loading' | null = null
): Crumb | null {
	// A telescope climbs to its observatory, another surface feature to its host, on
	// the Features tab: its neighbours, not the body's overview.
	if (focusable.kind === 'feature') {
		const { id, name } = focusable.body.data;
		if (site === 'loading') return null;
		if (site) return { label: site.name, target: { kind: 'feature', bodyId: id, ...site } };
		return name ? { label: name, target: { kind: 'focus', id, name, tab: 'features' } } : null;
	}
	if (focusable.kind === 'group') {
		const slug = focusable.slug;
		if (slug === COMPACT_OBJECTS) return categoryCrumb(PARENT_CATEGORY[slug]);
		if (slug.startsWith(CATEGORY_SLUG_PREFIX)) {
			// The property collections hang off Structure & Activity, the way the
			// ft- pages hang off Surface Features.
			if (isPropertyCollection(slug)) return categoryCrumb(CAT_STRUCTURE_ACTIVITY);
			if (slug === CAT_SOLAR_SYSTEM) return galaxyCrumb(homeGalaxy);
			const parent = PARENT_CATEGORY[slug];
			return parent ? categoryCrumb(parent) : null;
		}
		// A split-comet family is always a comet, regardless of orbit class.
		if (slug.startsWith(COMET_FAMILY_SLUG_PREFIX)) return categoryCrumb(CAT_COMETS);
		if (slug.startsWith(FEATURE_TYPE_SLUG_PREFIX)) return categoryCrumb(CAT_SURFACE_FEATURES);
		// A family climbs to the first family that contains it. A top family
		// climbs to its category page.
		if (isFamilySlug(slug)) {
			const parent = groupGlobal?.parent_families?.[0];
			if (!parent) return null;
			const label = familyLabel(parent);
			return { label, target: { kind: 'group', slug: parent, name: label } };
		}
		// A figure climbs to its culture, a culture to the Constellations page.
		if (slug.startsWith(SKY_CULTURE_SLUG_PREFIX)) {
			const parent = groupGlobal?.parent_group;
			if (!parent) return null;
			const label = parentGroupName ?? familyLabel(parent);
			return { label, target: { kind: 'group', slug: parent, name: label } };
		}
		const appliesTo = groupGlobal?.applies_to;
		// An orbit zone is a place; NEO and PHA are kinds of asteroid.
		if (appliesTo === 'small_body') {
			return categoryCrumb(classNameFromSlug(slug) ? CAT_SOLAR_SYSTEM : CAT_ASTEROIDS);
		}
		// Earth orbiters split between Satellites and Debris; the export resolves
		// which, since spent stages and breakup clouds look like any other fleet
		// from here.
		if (appliesTo === 'earth_sat') {
			return categoryCrumb(groupGlobal?.parent_category ?? CAT_SATELLITES);
		}
		// A mission collects craft, so it climbs where its craft do. Closes the
		// chain: a probe already climbs to its mission, which would otherwise end
		// there.
		if (appliesTo === 'probe') return categoryCrumb(CAT_PROBES);
		return null;
	}

	// A star or an inner node climbs to the root of its system. The root, a
	// lone star, a cluster, a galaxy and a group climb to the place that holds
	// them; a star that the export places in none, to the Sun's galaxy. A
	// planet climbs to its star.
	if (focusable.kind === 'star') {
		const { record } = focusable;
		if (starSystem) {
			const { id, name } = starSystem;
			return { label: name, target: { kind: 'focus', id: extrasolarObjectId(id), name } };
		}
		// The name of the root of a member is still on its way.
		const root = systemRoot(record);
		if (root !== null && root !== record.id) return null;
		const parent = record.metadata.parent;
		if (parent !== null && parent === homeGalaxy?.id) return galaxyCrumb(homeGalaxy);
		if (parent !== null) {
			// `place` trails the focus by a render.
			if (place?.id !== parent) return null;
			const { id, name, urlName, home } = place;
			// The galaxy of the Sun, before `homeGalaxy` loads.
			if (home) return galaxyCrumb({ id, name });
			return {
				label: name,
				target: { kind: 'focus', id: extrasolarObjectId(id), name: urlName }
			};
		}
		if (isPlace(record)) return null;
		return galaxyCrumb(homeGalaxy);
	}
	if (focusable.kind === 'planet') {
		const host = focusable.anchor.hostRecord;
		const name = localName(host) ?? String(host.id);
		return { label: name, target: { kind: 'focus', id: extrasolarObjectId(host.id), name } };
	}

	const data = focusable.body.data;

	// The Sun, the planets, the dwarf planets and the planetary systems sit in
	// the Solar System; their collections are cross-ref tiles.
	if (
		data.objectType === ObjectType.STAR ||
		data.objectType === ObjectType.PLANET ||
		data.objectType === ObjectType.DWARF_PLANET ||
		data.objectType === ObjectType.BARYCENTER
	)
		return categoryCrumb(CAT_SOLAR_SYSTEM);

	// Moon (planetary or small-body) → its host (planet, not the barycenter;
	// or the host asteroid). Must precede the URL-type branches: small-body
	// moons carry spkid- ids and would otherwise resolve to an orbit-class zone.
	if (data.objectType === ObjectType.MOON) {
		const { id, name } = moonHost(ctx, data.parentId, detail);
		// Land on the parent's Moons tab so the moon's siblings are in view. A
		// moon the catalogue names no host for has nowhere to climb to.
		return name && id ? { label: name, target: { kind: 'focus', id, name, tab: 'members' } } : null;
	}

	const localized = detail?.localized;

	// Split-comet fragment → its parent comet. Precedes the small-body branch: a
	// fragment carries a spkid- id and would otherwise resolve to its orbit-class
	// zone. A family is a kind, so a fragment with no intact parent takes the zone
	// and the family stays on its tile.
	const fragmentOf =
		detail?.global?.fragment_of && localizeLink(detail.global.fragment_of, localized);
	if (fragmentOf?.primary_type === 'object') {
		return {
			label: fragmentOf.name,
			// Parent comet's mesh isn't worth flying to — just select it.
			target: {
				kind: 'focus',
				id: fragmentOf.primary_id,
				name: fragmentOf.name,
				moveCamera: false
			}
		};
	}

	// A carried craft → the carrier whose position it borrows (Huygens → the
	// Cassini orbiter), not the mission that holds them both.
	const carriedBy = detail?.global?.carried_by && localizeLink(detail.global.carried_by, localized);
	if (carriedBy?.primary_type === 'object') {
		return {
			label: carriedBy.name,
			target: { kind: 'focus', id: carriedBy.primary_id, name: carriedBy.name }
		};
	}

	// Probe in a mission → the mission group page (primary craft and members
	// alike). Precedes the Probes-category fallback below.
	const mission = detail?.global?.mission ?? detail?.global?.part_of_mission;
	const missionLink = mission && localizeLink(mission, localized);
	if (missionLink) {
		return {
			label: missionLink.name,
			target: { kind: 'group', slug: missionLink.primary_id, name: missionLink.name }
		};
	}

	const urlType = urlTypeFromId(data.id);

	// Earth satellite → its constellation, else its orbit-class zone.
	if (urlType === UrlType.EarthSatellite) {
		// The export resolves the destination itself (ROCKET constellations land on
		// their lv- page, not a const- one that doesn't exist), so never re-derive
		// the slug from `celestrak.constellation_slug`.
		const con = detail?.localized?.constellation;
		if (con?.primary_type === 'group' && con.primary_id) {
			return {
				label: con.name,
				target: { kind: 'group', slug: con.primary_id, name: con.name }
			};
		}
		const ct = detail?.global?.celestrak;
		if (ct) {
			const classes = classifyEarthOrbit(ct.perigee, ct.apogee, data.i);
			if (classes.length > 0) return classGroup(classes[0]);
		}
		return null;
	}

	// Small body → its SBDB orbit-class zone.
	if (urlType === UrlType.SmallBody) {
		const cls = detail?.global?.sbdb?.class;
		return cls ? classGroup(cls) : null;
	}

	// Probe → the Probes category.
	if (urlType === UrlType.Probe) return categoryCrumb(CAT_PROBES);

	return null;
}
