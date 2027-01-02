/**
 * The breadcrumb tree: a place climbs to a place, a kind climbs to a kind, and
 * cross-ref tiles link the two.
 */

import { afterEach, describe, expect, it } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { PROPERTY_COLLECTION_SLUGS } from './category-config';
import { parentCrumb, type GalaxyPage, type PlacePage, type SitePage } from './breadcrumb';
import {
	CAT_ASTEROIDS,
	CAT_ASTRONOMICAL_OBJECTS,
	CAT_COMETS,
	CAT_CONSTELLATIONS,
	CAT_DEBRIS,
	CAT_DWARF_PLANETS,
	CAT_GALAXIES,
	CAT_MOONS,
	CAT_NEBULAE,
	CAT_PLANETS,
	CAT_PROBES,
	CAT_ROCKETS,
	CAT_RING_SYSTEMS,
	CAT_SATELLITES,
	CAT_SATELLITE_SYSTEMS,
	CAT_PLANETARY_SYSTEMS,
	CAT_SOLAR_SYSTEM,
	CAT_SPACECRAFT,
	CAT_STARS,
	CAT_STAR_SYSTEMS,
	CAT_STRUCTURE_ACTIVITY,
	CAT_SURFACE_FEATURES,
	COMPACT_OBJECTS
} from '#lib/fetch/groups/registry.ts';
import { ObjectType } from '#lib/types/objects.ts';
import type { Focusable } from './focusable';
import { ALPHA_CEN } from '#lib/scene/exoplanets/__fixtures__/system.ts';
import { GALAXY, galaxyRecord } from '#lib/fetch/extrasolar/__fixtures__/galaxy.ts';
import { EXTENDED_SLUG, type ExtrasolarRecord } from '#lib/fetch/extrasolar/lookup.ts';
import {
	ANDROMEDA,
	VIRGO,
	andromedaRecord,
	tucanaeRecord
} from '#lib/fetch/extrasolar/__fixtures__/places.ts';
import {
	pointSourceRecord,
	resolvedSystemRecord
} from '#lib/fetch/extrasolar/__fixtures__/record.ts';

const MOON = { data: { id: 'naif-301', name: 'Moon' } } as never;

afterEach(() => configureHost({}));

function featureFocusable(): Focusable {
	return { kind: 'feature', body: MOON, feature: { featureId: 1 } as never };
}

const telescopeCrumb = (site: SitePage | 'loading') =>
	parentCrumb(featureFocusable(), undefined, null, null, null, undefined, null, null, site);

describe('parentCrumb: surface features', () => {
	it('climbs from a feature to the Features tab of its host', () => {
		const crumb = parentCrumb(featureFocusable(), undefined, null, null);
		expect(crumb).toEqual({
			label: 'Moon',
			target: { kind: 'focus', id: 'naif-301', name: 'Moon', tab: 'features' }
		});
	});

	it('climbs from a telescope to its observatory', () => {
		const site: SitePage = { featureId: 'palomar', name: 'Palomar Observatory' };
		expect(telescopeCrumb(site)).toEqual({
			label: 'Palomar Observatory',
			target: {
				kind: 'feature',
				bodyId: 'naif-301',
				featureId: 'palomar',
				name: 'Palomar Observatory'
			}
		});
	});

	it('has no crumb for a telescope while its observatory loads', () => {
		expect(telescopeCrumb('loading')).toBeNull();
	});

	it('climbs from a type page to the Surface Features category', () => {
		const crumb = parentCrumb({ kind: 'group', slug: 'ft-mons' }, undefined, null, null);
		expect(crumb?.target).toMatchObject({ kind: 'group', slug: CAT_SURFACE_FEATURES });
	});

	it('climbs from every property collection to Structure & Activity, not the root', () => {
		// Iterated rather than listed: the hand-written list here had gone stale
		// against the config table twice, and each page it missed breadcrumbed
		// past its own parent to the root.
		expect(PROPERTY_COLLECTION_SLUGS.length).toBeGreaterThan(6);
		for (const slug of PROPERTY_COLLECTION_SLUGS) {
			const crumb = parentCrumb({ kind: 'group', slug }, undefined, null, null);
			expect(crumb?.target, slug).toMatchObject({
				kind: 'group',
				slug: 'cat-structure-activity'
			});
		}
	});
});

describe('parentCrumb: star families', () => {
	const family = (parents?: string[]) =>
		({ slug: 'star-red-dwarf', type: 'star_family', parent_families: parents }) as never;

	it('climbs to the first family that contains it', () => {
		const crumb = parentCrumb(
			{ kind: 'group', slug: 'star-rr-lyrae-variable' },
			undefined,
			null,
			family(['star-horizontal-branch', 'star-variable-star'])
		);
		expect(crumb?.target).toMatchObject({ kind: 'group', slug: 'star-horizontal-branch' });
	});

	it('climbs from a top family to the Stars page', () => {
		const crumb = parentCrumb(
			{ kind: 'group', slug: 'star-giant' },
			undefined,
			null,
			family(['cat-stars'])
		);
		expect(crumb?.target).toMatchObject({ kind: 'group', slug: 'cat-stars' });
	});

	it('climbs from the Stars page to Astronomical Objects', () => {
		const crumb = parentCrumb({ kind: 'group', slug: 'cat-stars' }, undefined, null, null);
		expect(crumb?.target).toMatchObject({ kind: 'group', slug: CAT_ASTRONOMICAL_OBJECTS });
	});
});

describe('parentCrumb: compact objects', () => {
	it('climbs from the root of the tree, which has no parent family, to Astronomical Objects', () => {
		const crumb = parentCrumb({ kind: 'group', slug: COMPACT_OBJECTS }, undefined, null, {
			slug: COMPACT_OBJECTS,
			type: 'star_family'
		} as never);
		expect(crumb?.target).toMatchObject({ kind: 'group', slug: CAT_ASTRONOMICAL_OBJECTS });
	});

	it('climbs from a family to the family that contains it', () => {
		const crumb = parentCrumb({ kind: 'group', slug: 'star-white-dwarf' }, undefined, null, {
			slug: 'star-white-dwarf',
			type: 'star_family',
			parent_families: [COMPACT_OBJECTS]
		} as never);
		expect(crumb?.target).toMatchObject({ kind: 'group', slug: COMPACT_OBJECTS });
	});
});

describe('parentCrumb: galaxy families', () => {
	const family = (parents: string[]) =>
		({ slug: 'galaxy-bl-lac', type: 'galaxy_family', parent_families: parents }) as never;

	it('climbs to the first family that contains it', () => {
		const crumb = parentCrumb(
			{ kind: 'group', slug: 'galaxy-bl-lac' },
			undefined,
			null,
			family(['galaxy-blazar'])
		);
		expect(crumb?.target).toMatchObject({ kind: 'group', slug: 'galaxy-blazar' });
	});

	it('climbs from a top family to the Galaxies page, by its name', () => {
		const crumb = parentCrumb(
			{ kind: 'group', slug: 'galaxy-active' },
			undefined,
			null,
			family(['cat-galaxies'])
		);
		expect(crumb).toEqual({
			label: 'Galaxies',
			target: { kind: 'group', slug: 'cat-galaxies', name: 'Galaxies' }
		});
	});

	it('climbs from the Galaxies page to the astronomical objects', () => {
		const crumb = parentCrumb({ kind: 'group', slug: 'cat-galaxies' }, undefined, null, null);
		expect(crumb?.target).toMatchObject({ kind: 'group', slug: CAT_ASTRONOMICAL_OBJECTS });
	});
});

describe('parentCrumb: sky pages', () => {
	it('climbs from a figure to its culture, by the name of the culture', () => {
		const crumb = parentCrumb(
			{ kind: 'group', slug: 'culture-modern_iau', figure: 'Ori' },
			undefined,
			null,
			{ parent_group: 'culture-modern_iau' } as never,
			null,
			'Moderne (UAI)'
		);
		expect(crumb).toEqual({
			label: 'Moderne (UAI)',
			target: { kind: 'group', slug: 'culture-modern_iau', name: 'Moderne (UAI)' }
		});
	});

	it('climbs from a culture to the Constellations page, and on to Stars', () => {
		const crumb = parentCrumb({ kind: 'group', slug: 'culture-aztec' }, undefined, null, {
			slug: 'culture-aztec',
			parent_group: 'cat-constellations'
		} as never);
		expect(crumb?.target).toMatchObject({ kind: 'group', slug: 'cat-constellations' });
	});
});

describe('parentCrumb: planet families', () => {
	it('climbs to the first family that contains it', () => {
		const crumb = parentCrumb({ kind: 'group', slug: 'planet-jupiter-analogue' }, undefined, null, {
			slug: 'planet-jupiter-analogue',
			parent_families: ['planet-cold-jupiter']
		} as never);
		expect(crumb?.target).toMatchObject({ kind: 'group', slug: 'planet-cold-jupiter' });
	});

	it('climbs from a top family to the Planets page, named as the category', () => {
		const crumb = parentCrumb({ kind: 'group', slug: 'planet-giant-planet' }, undefined, null, {
			slug: 'planet-giant-planet',
			parent_families: [CAT_PLANETS]
		} as never);
		expect(crumb).toEqual({
			label: 'Planets',
			target: { kind: 'group', slug: CAT_PLANETS, name: 'Planets' }
		});
	});
});

describe('parentCrumb: nebula families', () => {
	// The parent families of each page, as the export writes them.
	const PARENTS: Record<string, string> = {
		'nebula-h-ii-region': 'nebula-diffuse',
		'nebula-reflection': 'nebula-diffuse',
		'nebula-dark': 'nebula-diffuse',
		'nebula-diffuse': CAT_NEBULAE,
		'nebula-molecular-cloud': CAT_NEBULAE,
		'nebula-bipolar': 'nebula-planetary',
		'nebula-planetary': CAT_NEBULAE,
		'nebula-pulsar-wind': 'nebula-supernova-remnant',
		'nebula-supernova-remnant': CAT_NEBULAE,
		'nebula-herbig-haro-object': CAT_NEBULAE,
		'nebula-protoplanetary': CAT_NEBULAE
	};
	const climb = (slug: string): string[] => {
		const crumb = parentCrumb({ kind: 'group', slug }, undefined, null, {
			slug,
			type: 'nebula_family',
			parent_families: PARENTS[slug] ? [PARENTS[slug]] : undefined
		} as never);
		const target = crumb?.target;
		if (!target || target.kind !== 'group') return [];
		return [target.slug, ...climb(target.slug)];
	};

	it('climbs each family to the Nebulae page, then Astronomical Objects', () => {
		const top = [CAT_NEBULAE, CAT_ASTRONOMICAL_OBJECTS];
		expect(climb('nebula-bipolar')).toEqual(['nebula-planetary', ...top]);
		expect(climb('nebula-pulsar-wind')).toEqual(['nebula-supernova-remnant', ...top]);
		expect(climb('nebula-dark')).toEqual(['nebula-diffuse', ...top]);
		for (const slug of Object.keys(PARENTS)) expect(climb(slug).slice(-2), slug).toEqual(top);
	});

	it('names the Nebulae page as the category', () => {
		const crumb = parentCrumb({ kind: 'group', slug: 'nebula-planetary' }, undefined, null, {
			slug: 'nebula-planetary',
			parent_families: [CAT_NEBULAE]
		} as never);
		expect(crumb).toEqual({
			label: 'Nebulae',
			target: { kind: 'group', slug: CAT_NEBULAE, name: 'Nebulae' }
		});
	});
});

describe('parentCrumb: the category tree', () => {
	const parentOf = (slug: string) => parentCrumb({ kind: 'group', slug }, undefined, null, null);

	it('has no crumb for a root, the Solar System too where the export names no galaxy', () => {
		for (const slug of [
			CAT_ASTRONOMICAL_OBJECTS,
			CAT_CONSTELLATIONS,
			CAT_SURFACE_FEATURES,
			CAT_STRUCTURE_ACTIVITY,
			CAT_SPACECRAFT,
			CAT_SOLAR_SYSTEM
		]) {
			expect(parentOf(slug), slug).toBeNull();
		}
	});

	it('climbs from the natural kinds to Astronomical Objects', () => {
		for (const slug of [
			CAT_PLANETARY_SYSTEMS,
			CAT_STARS,
			CAT_STAR_SYSTEMS,
			CAT_GALAXIES,
			CAT_NEBULAE
		]) {
			expect(parentOf(slug)?.target, slug).toMatchObject({ slug: CAT_ASTRONOMICAL_OBJECTS });
		}
	});

	it('climbs from the kinds of body to Planetary Systems', () => {
		for (const slug of [
			CAT_PLANETS,
			CAT_DWARF_PLANETS,
			CAT_ASTEROIDS,
			CAT_COMETS,
			CAT_SATELLITE_SYSTEMS
		]) {
			expect(parentOf(slug)?.target, slug).toMatchObject({ slug: CAT_PLANETARY_SYSTEMS });
		}
	});

	it('climbs from what orbits a planet to Satellite Systems', () => {
		for (const slug of [CAT_MOONS, CAT_RING_SYSTEMS]) {
			expect(parentOf(slug)?.target, slug).toMatchObject({ slug: CAT_SATELLITE_SYSTEMS });
		}
	});

	it('climbs from the collections of craft to Spacecraft', () => {
		for (const slug of [CAT_SATELLITES, CAT_DEBRIS, CAT_PROBES, CAT_ROCKETS]) {
			expect(parentOf(slug)?.target, slug).toMatchObject({ slug: CAT_SPACECRAFT });
		}
	});

	it('climbs from an orbit zone, a place, to the Solar System', () => {
		const crumb = parentCrumb({ kind: 'group', slug: 'class-MBA' }, undefined, null, {
			applies_to: 'small_body'
		} as never);
		expect(crumb?.target).toMatchObject({ slug: CAT_SOLAR_SYSTEM });
	});

	it('keeps NEO and PHA, kinds of asteroid, on Asteroids', () => {
		const crumb = parentCrumb({ kind: 'group', slug: 'flag-neo' }, undefined, null, {
			applies_to: 'small_body'
		} as never);
		expect(crumb?.target).toMatchObject({ slug: CAT_ASTEROIDS });
	});

	it('keeps an Earth orbit zone, a kind of satellite, on its category', () => {
		const crumb = parentCrumb({ kind: 'group', slug: 'class-LEO' }, undefined, null, {
			applies_to: 'earth_sat',
			parent_category: CAT_SATELLITES
		} as never);
		expect(crumb?.target).toMatchObject({ slug: CAT_SATELLITES });
	});

	it('takes a rocket to the category its bundle names', () => {
		const crumb = parentCrumb({ kind: 'group', slug: 'lv-saturn' }, undefined, null, {
			applies_to: 'earth_sat',
			parent_category: CAT_ROCKETS
		} as never);
		expect(crumb?.target).toMatchObject({ slug: CAT_ROCKETS });
	});

	it('keeps a split-comet family, a kind of comet, on Comets', () => {
		const crumb = parentOf('comet-family-483p');
		expect(crumb?.target).toMatchObject({ slug: CAT_COMETS });
	});
});

describe('parentCrumb: the planets of the Solar System', () => {
	it('climbs from a planet to the Solar System page', () => {
		const jupiter = {
			kind: 'body',
			body: { data: { id: 'naif-599', name: 'Jupiter', objectType: ObjectType.PLANET } }
		} as never;
		expect(parentCrumb(jupiter, undefined, null, null)?.target).toEqual({
			kind: 'group',
			slug: CAT_SOLAR_SYSTEM,
			name: 'Solar System'
		});
	});

	it('climbs from the Sun to the Solar System page', () => {
		const sun = {
			kind: 'body',
			body: { data: { id: 'naif-10', name: 'Sun', objectType: ObjectType.STAR } }
		} as never;
		expect(parentCrumb(sun, undefined, null, null)?.target).toMatchObject({
			slug: CAT_SOLAR_SYSTEM
		});
	});

	it('climbs from a dwarf planet to the Solar System page', () => {
		const pluto = {
			kind: 'body',
			body: { data: { id: 'naif-999', name: 'Pluto', objectType: ObjectType.DWARF_PLANET } }
		} as never;
		expect(parentCrumb(pluto, undefined, null, null)?.target).toMatchObject({
			slug: CAT_SOLAR_SYSTEM
		});
	});
});

/** The galaxy that the export names as the Sun's. */
const MILKY_WAY: GalaxyPage = { id: GALAXY, name: 'Voie lactée' };

function starFocusable(record: ExtrasolarRecord): Focusable {
	return { kind: 'star', body: {} as never, record };
}

const galaxyCrumb = {
	label: 'Voie lactée',
	target: { kind: 'focus', id: `x-${GALAXY}`, name: 'Voie lactée', keepView: true }
};

describe('parentCrumb: the stars of a star system', () => {
	const ROOT = 597894079;
	const member = pointSourceRecord([]);
	member.metadata.system = ROOT;
	const toliman = starFocusable(member);

	it('climbs from a star to the root of its system', () => {
		const root = { id: ROOT, name: 'Alpha Centauri' };
		const crumb = parentCrumb(toliman, undefined, null, null, root, undefined, MILKY_WAY);
		expect(crumb).toEqual({
			label: 'Alpha Centauri',
			target: { kind: 'focus', id: 'x-597894079', name: 'Alpha Centauri' }
		});
	});

	it('has no crumb while the name of its root loads, not the galaxy for a moment', () => {
		expect(parentCrumb(toliman, undefined, null, null, null, undefined, MILKY_WAY)).toBeNull();
	});
});

describe('parentCrumb: a nebula', () => {
	const nebula = (parent: number | null): Focusable => {
		const record = galaxyRecord();
		return starFocusable({
			...record,
			metadata: { ...record.metadata, class: 'H II region', parent },
			rows: new Map(),
			home: EXTENDED_SLUG
		});
	};
	const LMC = {
		id: 31,
		name: 'Grand Nuage de Magellan',
		urlName: 'Grand Nuage de Magellan',
		home: false
	};

	it('climbs to its galaxy where that is not the Sun’s, once its name loads', () => {
		const crumb = parentCrumb(
			nebula(LMC.id),
			undefined,
			null,
			null,
			null,
			undefined,
			MILKY_WAY,
			LMC
		);
		expect(crumb).toEqual({
			label: 'Grand Nuage de Magellan',
			target: { kind: 'focus', id: 'x-31', name: 'Grand Nuage de Magellan' }
		});
		expect(
			parentCrumb(nebula(LMC.id), undefined, null, null, null, undefined, MILKY_WAY, null)
		).toBeNull();
	});

	it('climbs to the galaxy of the Sun where that is its parent, or it has none', () => {
		for (const parent of [GALAXY, null]) {
			expect(
				parentCrumb(nebula(parent), undefined, null, null, null, undefined, MILKY_WAY)
			).toEqual(galaxyCrumb);
		}
	});
});

describe('parentCrumb: the galaxy of the Sun', () => {
	const climb = (focusable: Focusable, galaxy: GalaxyPage | null = MILKY_WAY) =>
		parentCrumb(focusable, undefined, null, null, null, undefined, galaxy);
	const loneStar = starFocusable(pointSourceRecord([]));
	const systemRoot = starFocusable(resolvedSystemRecord(597894079, 564339647));
	const solarSystem: Focusable = { kind: 'group', slug: CAT_SOLAR_SYSTEM };

	it('is above the root of a star system, under its name in the language', () => {
		expect(climb(systemRoot)).toEqual(galaxyCrumb);
	});

	it('is above a lone star', () => {
		expect(climb(loneStar)).toEqual(galaxyCrumb);
	});

	it('is above the Solar System page', () => {
		expect(climb(solarSystem)).toEqual(galaxyCrumb);
	});

	it('opens over the view, with no camera move', () => {
		expect(climb(loneStar)?.target).toMatchObject({ kind: 'focus', keepView: true });
		expect(climb(loneStar)?.target).not.toHaveProperty('moveCamera');
	});

	it('is a root itself', () => {
		expect(climb(starFocusable(galaxyRecord()))).toBeNull();
	});

	it('is no crumb with no extrasolar export, or an export that names none', () => {
		for (const focusable of [systemRoot, loneStar, solarSystem]) {
			expect(climb(focusable, null)).toBeNull();
		}
	});

	it('is above no other root, and no planet or body', () => {
		for (const slug of [CAT_ASTRONOMICAL_OBJECTS, CAT_SPACECRAFT]) {
			expect(climb({ kind: 'group', slug }), slug).toBeNull();
		}
		const sun = { kind: 'body', body: { data: { id: 'naif-10', objectType: ObjectType.STAR } } };
		expect(climb(sun as never)?.target).toMatchObject({ kind: 'group', slug: CAT_SOLAR_SYSTEM });
	});
});

describe('parentCrumb: places', () => {
	const within = (record: ExtrasolarRecord, parent: number | null): Focusable => {
		record.metadata.parent = parent;
		return starFocusable(record);
	};
	const climb = (
		focusable: Focusable,
		place: PlacePage | null,
		homeGalaxy: GalaxyPage | null = MILKY_WAY
	) => parentCrumb(focusable, undefined, null, null, null, undefined, homeGalaxy, place);
	const virgo = { id: VIRGO, name: 'Virgo Cluster', urlName: 'Virgo Cluster', home: false };

	it('climbs from a galaxy to the group that holds it', () => {
		expect(climb(within(andromedaRecord(), VIRGO), virgo)).toEqual({
			label: 'Virgo Cluster',
			target: { kind: 'focus', id: `x-${VIRGO}`, name: 'Virgo Cluster' }
		});
	});

	it('shows a nameless group by its class, with no name in its URL', () => {
		const group = { id: VIRGO, name: 'Galaxy group', urlName: '', home: false };
		expect(climb(within(andromedaRecord(), VIRGO), group)).toEqual({
			label: 'Galaxy group',
			target: { kind: 'focus', id: `x-${VIRGO}`, name: '' }
		});
	});

	it('has no crumb while its place loads, nor the place of the object before', () => {
		const galaxy = within(andromedaRecord(), VIRGO);
		expect(climb(galaxy, null)).toBeNull();
		const before = { id: ANDROMEDA, name: 'Andromeda Galaxy', urlName: '', home: false };
		expect(climb(galaxy, before)).toBeNull();
	});

	it('climbs from a cluster of the Milky Way to the galaxy of the Sun', () => {
		expect(climb(within(tucanaeRecord(), GALAXY), null)).toEqual(galaxyCrumb);
	});

	it('keeps the view on the galaxy of the Sun before the home galaxy loads', () => {
		const home = { ...MILKY_WAY, urlName: 'Voie lactée', home: true };
		expect(climb(within(tucanaeRecord(), GALAXY), home, null)).toEqual(galaxyCrumb);
	});

	it('is a root where the export names no place above it', () => {
		expect(climb(within(andromedaRecord(), null), null)).toBeNull();
	});
});

describe('parentCrumb: planetary systems', () => {
	function barycenter(id: string): Focusable {
		return {
			kind: 'body',
			body: { data: { id, name: id, objectType: ObjectType.BARYCENTER } }
		} as never;
	}

	it('climbs from a planetary system to the Solar System', () => {
		const crumb = parentCrumb(barycenter('naif-5'), undefined, null, null);
		expect(crumb?.target).toMatchObject({ kind: 'group', slug: CAT_SOLAR_SYSTEM });
	});

	it('climbs from the Solar System barycenter to the Solar System', () => {
		const crumb = parentCrumb(barycenter('naif-0'), undefined, null, null);
		expect(crumb?.target).toMatchObject({ kind: 'group', slug: CAT_SOLAR_SYSTEM });
	});
});

describe('parentCrumb: planets of other stars', () => {
	it('climbs from a planet to the star it orbits', () => {
		const p = ALPHA_CEN.planets[2];
		const anchor = {
			host: p.host,
			number: p.number,
			system: ALPHA_CEN.system,
			planet: p,
			hostRecord: ALPHA_CEN.hosts[1]
		};
		const crumb = parentCrumb({ kind: 'planet', body: MOON, anchor }, undefined, null, null);
		expect(crumb).toEqual({
			label: 'Star 564339647',
			target: { kind: 'focus', id: 'x-564339647', name: 'Star 564339647' }
		});
	});

	it("names the star as its system file does in the reader's language", () => {
		configureHost({ locale: () => 'ru' });
		const p = ALPHA_CEN.planets[0];
		const anchor = {
			host: p.host,
			number: p.number,
			system: ALPHA_CEN.system,
			planet: p,
			hostRecord: { ...ALPHA_CEN.hosts[0], names: { ru: 'Проксима Центавра' } }
		};
		const crumb = parentCrumb({ kind: 'planet', body: MOON, anchor }, undefined, null, null);
		expect(crumb?.label).toBe('Проксима Центавра');
	});
});

describe('parentCrumb: the pages a body links to', () => {
	it('climbs from a fragment with no intact parent to its zone, not its family', () => {
		const fragment = {
			kind: 'body',
			body: { data: { id: 'spkid-1', name: 'C/1', objectType: ObjectType.COMET } }
		} as never;
		const detail = {
			global: {
				fragment_of: { primary_type: 'group', primary_id: 'comet-family-483p', name: '483P' },
				sbdb: { class: 'JFc' }
			},
			localized: {}
		} as never;
		expect(parentCrumb(fragment, undefined, detail, null)?.target).toMatchObject({
			slug: 'class-JFc'
		});
	});

	function body(id: string, objectType: ObjectType, parentId = ''): Focusable {
		return { kind: 'body', body: { data: { id, name: id, objectType, parentId } } } as never;
	}

	it('climbs from a moon to the planet its bundle names, past the barycenter', () => {
		const detail = {
			global: { id: 'naif-501', name: 'Io', type: 'moon', parent_name: 'Jupiter' },
			localized: { parent_name: 'Юпитер' }
		} as never;
		const crumb = parentCrumb(body('naif-501', ObjectType.MOON, 'naif-5'), undefined, detail, null);
		expect(crumb).toEqual({
			label: 'Юпитер',
			target: { kind: 'focus', id: 'naif-599', name: 'Юпитер', tab: 'members' }
		});
	});

	it('names the moon host by the body it links to while the bundle loads', () => {
		const bodies: Record<string, { data: { id: string; name: string } }> = {
			'naif-5': { data: { id: 'naif-5', name: 'Jupiter system' } },
			'naif-599': { data: { id: 'naif-599', name: 'Jupiter' } }
		};
		const ctx = (ids: string[]) =>
			({ getBody: (id: string) => (ids.includes(id) ? bodies[id] : undefined) }) as never;
		const io = body('naif-501', ObjectType.MOON, 'naif-5');
		expect(parentCrumb(io, ctx(['naif-5', 'naif-599']), null, null)?.target).toEqual({
			kind: 'focus',
			id: 'naif-599',
			name: 'Jupiter',
			tab: 'members'
		});
		// The planet is culled: the barycenter's name would label a link to the
		// planet, so the crumb waits for the bundle.
		expect(parentCrumb(io, ctx(['naif-5']), null, null)).toBeNull();
	});

	it('names a mission and a carrier by the names of their pages in the language', () => {
		const mission = {
			name: 'Cassini–Huygens',
			primary_type: 'group',
			primary_id: 'mission-cassini'
		};
		const carrier = { name: 'Cassini', primary_type: 'object', primary_id: 'probe-82' };
		const probe = body('probe-150', ObjectType.SPACECRAFT);
		const localized = { link_names: { 'mission-cassini': 'Кассини — Гюйгенс' } };
		const inMission = parentCrumb(
			probe,
			undefined,
			{ global: { part_of_mission: mission }, localized } as never,
			null
		);
		expect(inMission?.label).toBe('Кассини — Гюйгенс');
		const carried = parentCrumb(
			probe,
			undefined,
			{ global: { carried_by: carrier, part_of_mission: mission }, localized } as never,
			null
		);
		// No name of its own in the language: the global name of the link.
		expect(carried?.label).toBe('Cassini');
	});
});
