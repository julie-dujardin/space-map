import { afterEach, describe, expect, it, vi } from 'vitest';

const env = vi.hoisted(() => ({}) as Record<string, string | undefined>);
// Getters, so a test can change a value after the import.
vi.mock('$app/env/public', () => ({
	get PUBLIC_MEILI_URL() {
		return env.PUBLIC_MEILI_URL;
	},
	get PUBLIC_MEILI_SEARCH_KEY() {
		return env.PUBLIC_MEILI_SEARCH_KEY;
	},
	PUBLIC_TURNSTILE_SITEKEY: undefined
}));

import { configureHost } from '#lib/host.ts';
import {
	endKeyHold,
	isExtrasolarHit,
	localizedName,
	planetHostName,
	searchBodies,
	searchBodyFeatures,
	searchEndpoints,
	searchGroupMembers,
	toHit,
	type GroupHit,
	type PlanetHit
} from './client';
import { dotted } from '#lib/format/bidi.ts';
import { secondaryLine } from './format';

/** The search documents of the extrasolar export, as the index stores them. */
const PLANET = {
	id: 'x-27424668-b-1',
	kind: 'planet',
	name: 'Proxima Cen b',
	planet: {
		host_id: 'x-27424668',
		number: 1,
		system_id: 'x-27424668',
		host_name: 'Proxima Centauri',
		designation: 'Proxima Cen b',
		class: 'planet',
		status: 'confirmed',
		aliases: ['Proxima b'],
		discovery_year: 2016,
		discovery_method: 'Radial Velocity'
	}
};
const HOST = {
	id: 'x-27424668',
	kind: 'object',
	name: 'Proxima Centauri',
	planet_count: 3,
	object: { id: 'x-27424668', type: 'star', extrasolar: true }
};
const resolve = { bodyName: (id: string) => id, featureTypeLabel: (code: string) => code };

describe('extrasolar search hits', () => {
	it('lifts a planet out of its document, keyed by its scene id', () => {
		const hit = toHit(PLANET);
		expect(hit).toMatchObject({
			kind: 'planet',
			id: 'x-27424668-b-1',
			name: 'Proxima Cen b',
			host_id: 'x-27424668',
			number: 1,
			host_name: 'Proxima Centauri',
			class: 'planet'
		});
		expect(secondaryLine(hit, resolve).text).toBe('planet of Proxima Centauri');
		const dwarf = toHit({ ...PLANET, planet: { ...PLANET.planet, class: 'brown dwarf' } });
		expect(secondaryLine(dwarf, resolve).text).toBe('brown dwarf of Proxima Centauri');
	});

	it("names a planet's star in the language of the reader, else by its global name", () => {
		const hit = toHit({
			...PLANET,
			planet: { ...PLANET.planet, host_name_ru: 'Проксима Центавра' }
		}) as PlanetHit;
		expect(planetHostName(hit, 'ru')).toBe('Проксима Центавра');
		expect(planetHostName(hit, 'de')).toBe('Proxima Centauri');
	});

	it('reads a host as an object of the catalogue, with its planets', () => {
		const hit = toHit(HOST);
		expect(hit).toMatchObject({
			kind: 'object',
			id: 'x-27424668',
			extrasolar: true,
			planet_count: 3
		});
		expect(secondaryLine(hit, resolve).text).toBe('star with 3 planets');
		const pulsar = toHit({
			...HOST,
			planet_count: 1,
			object: { ...HOST.object, type: 'pulsar' }
		});
		expect(secondaryLine(pulsar, resolve).text).toBe('pulsar with 1 planet');
		const hole = toHit({
			...HOST,
			planet_count: undefined,
			object: { ...HOST.object, type: 'black_hole' }
		});
		expect(secondaryLine(hole, resolve).text).toBe('black hole');
	});

	it('tells the stars and planets of other systems from the rest', () => {
		expect(isExtrasolarHit(toHit(PLANET))).toBe(true);
		expect(isExtrasolarHit(toHit(HOST))).toBe(true);
		const sun = toHit({
			id: 'naif-10',
			kind: 'object',
			name: 'Sun',
			object: { id: 'naif-10', type: 'star' }
		});
		expect(isExtrasolarHit(sun)).toBe(false);
	});
});

describe('endpoint search', () => {
	// The client is built once per module, so every test talks to this one mock.
	const search = vi.fn();
	Object.assign(env, {
		PUBLIC_MEILI_URL: 'https://search.example',
		PUBLIC_MEILI_SEARCH_KEY: 'test-key'
	});
	vi.doMock('meilisearch', () => ({
		Meilisearch: class {
			index() {
				return { search };
			}
		}
	}));
	const sun = {
		id: 'naif-10',
		kind: 'object',
		name: 'Sun',
		object: { id: 'naif-10', type: 'star' }
	};

	afterEach(() => configureHost({}));

	it('says which system a star is in, ahead of its description', () => {
		const object = {
			...HOST.object,
			system_id: 'x-1',
			system_name: 'Kepler-16'
		};
		expect(secondaryLine(toHit({ ...HOST, object }), resolve).text).toBe('star in Kepler-16');
		const described = toHit({ ...HOST, object, description_en: 'A dwarf star' });
		expect(secondaryLine(described, resolve).text).toBe(
			dotted(['star in Kepler-16', 'A dwarf star'])
		);
	});

	it('gives its own direction to a lone description, and to no composed line', () => {
		const alone = toHit({ ...HOST, description_en: 'A dwarf star' });
		expect(secondaryLine(alone, resolve)).toEqual({ text: 'A dwarf star', dir: 'auto' });
		expect(secondaryLine(toHit(HOST), resolve).dir).toBeUndefined();
	});

	it('counts the stars of a system, with its planets', () => {
		const object = { ...HOST.object, type: 'binary_star' };
		const system = { ...HOST, object, planet_count: undefined, star_count: 2 };
		expect(secondaryLine(toHit(system), resolve).text).toBe('binary star · 2 stars');
		expect(secondaryLine(toHit({ ...system, planet_count: 1 }), resolve).text).toBe(
			'binary star · 2 stars · 1 planet'
		);
	});

	it('counts the moons of a satellite system', () => {
		const object = { id: 'naif-5', type: 'barycenter' };
		const system = { id: 'b-naif-5', kind: 'object', name: 'Jupiter system', object };
		const hit = toHit({ ...system, moon_count: 116, description_en: 'barycenter' });
		expect(secondaryLine(hit, resolve).text).toBe('116 moons');
	});

	it('gives a star with a companion alone no planets', () => {
		const star = { ...HOST, planet_count: undefined };
		expect(secondaryLine(toHit(star), resolve).text).toBe('star');
	});

	it('leaves the line of a star in no system, and of a system with no name', () => {
		const object = { ...HOST.object, system_id: 'x-1', system_name: null };
		expect(secondaryLine(toHit({ ...HOST, object }), resolve).text).toBe('star with 3 planets');
	});

	it('leaves out every extrasolar class before the result limit, but the Sun', async () => {
		search.mockResolvedValue({ hits: [sun, HOST, PLANET] });

		const hits = await searchEndpoints('PSR', 'en', 5);

		expect(search).toHaveBeenLastCalledWith('PSR', {
			limit: 5,
			locales: ['en'],
			filter:
				'kind != "group" AND kind != "planet" AND ' +
				'(object.type NOT IN ["star", "pulsar", "binary_pulsar", "magnetar", "white_dwarf", "brown_dwarf", "binary_star", "multiple_star", "black_hole", "galaxy", "star_cluster", "galaxy_group", "nebula"] OR object.id = "naif-10")'
		});
		expect(hits.map((h) => h.id)).toEqual(['naif-10']);
	});

	it('offers the stars, planets and galaxies of other systems where the host serves them', async () => {
		configureHost({ tilesUrl: 'https://extrasolar.example' });
		const system = {
			...HOST,
			id: 'x-597894079',
			object: { id: 'x-597894079', type: 'multiple_star' }
		};
		search.mockResolvedValue({ hits: [sun, HOST, system, PLANET] });

		const hits = await searchEndpoints('Centauri', 'en', 5);

		// A galaxy, a star cluster, a group or a nebula is an end too.
		expect(search).toHaveBeenLastCalledWith('Centauri', {
			limit: 5,
			locales: ['en'],
			filter: 'kind != "group"'
		});
		expect(hits.map((h) => [h.kind, h.id])).toEqual([
			['object', 'naif-10'],
			['object', 'x-27424668'],
			['object', 'x-597894079'],
			['planet', 'x-27424668-b-1']
		]);
	});

	it('keeps the Δv map to the solar system where the host serves other stars', async () => {
		configureHost({ tilesUrl: 'https://extrasolar.example' });
		search.mockResolvedValue({ hits: [] });

		await searchBodies('Centauri', 'en', 5);

		expect(search.mock.lastCall?.[1].filter).toContain('object.type NOT IN ["star"');
	});

	it.each(['cat-stars', 'cat-planets', 'cat-star-systems', 'star-red-dwarf', 'planet-hot-jupiter'])(
		'lists the members of %s by their class, planets included',
		async (slug) => {
			configureHost({ tilesUrl: 'https://extrasolar.example' });
			search.mockResolvedValue({ hits: [HOST, PLANET], estimatedTotalHits: 2 });

			const page = await searchGroupMembers(slug, 30, 10, 'en');

			expect(search.mock.lastCall?.[1]).toMatchObject({
				filter: `classes = "${slug}"`,
				offset: 30,
				limit: 10
			});
			expect(page.hits.map((h) => h.kind)).toEqual(['object', 'planet']);
		}
	);

	it('leaves a class page to its own list where the host serves no extrasolar export', async () => {
		configureHost({ tilesUrl: '' });
		search.mockClear();

		const page = await searchGroupMembers('cat-stars', 0, 10, 'en');

		expect(page).toEqual({ hits: [], estimatedTotalHits: 0 });
		expect(search).not.toHaveBeenCalled();
	});

	it('keeps the stars of other systems off the Solar System page', async () => {
		configureHost({ tilesUrl: 'https://extrasolar.example' });
		search.mockResolvedValue({ hits: [], estimatedTotalHits: 0 });

		await searchGroupMembers('cat-solar-system', 0, 10, 'en');

		expect(search.mock.lastCall?.[1].filter).toContain('object.type NOT IN ["star"');
	});

	it('lists what a rocket launched, not its stages', async () => {
		search.mockResolvedValue({ hits: [], estimatedTotalHits: 5 });

		await searchGroupMembers('lv-falcon', 0, 10, 'en');

		expect(search.mock.lastCall?.[1].filter).toBe('object.launch_vehicle = "lv-falcon"');
	});

	it('lists the stages of a family that launched nothing itself', async () => {
		search.mockResolvedValue({ hits: [], estimatedTotalHits: 0 });

		await searchGroupMembers('lv-fregat', 0, 10, 'en');

		expect(search.mock.lastCall?.[1].filter).toBe('object.groups = "lv-fregat"');
	});

	it('lists the rocket families on the Rockets page', async () => {
		search.mockResolvedValue({ hits: [], estimatedTotalHits: 0 });

		await searchGroupMembers('cat-rockets', 0, 10, 'en');

		expect(search.mock.lastCall?.[1].filter).toBe('group.type = "launch_vehicle"');
	});

	it('orders features by launches first, which only launch sites have', async () => {
		search.mockResolvedValue({ hits: [], estimatedTotalHits: 0 });
		await searchBodyFeatures('naif-399', 0, 10, 'en');
		expect(search.mock.lastCall?.[1].sort).toEqual([
			'feature.launches:desc',
			'sitelinks_count:desc',
			'diameter_km:desc'
		]);
	});
});

describe('group hits', () => {
	it('keeps the ground feature of a launch range, with its own names', () => {
		const hit = toHit({
			id: 'site-baikonur',
			kind: 'group',
			name: 'Baikonur Cosmodrome',
			group: { slug: 'site-baikonur', type: 'launch_site' },
			feature: {
				feature_id: 'baikonur',
				body_id: 'naif-399',
				name: 'Baikonur',
				name_fr: 'Baïkonour'
			}
		}) as GroupHit;
		expect(hit.feature).toMatchObject({ feature_id: 'baikonur', body_id: 'naif-399' });
		expect(localizedName(hit.feature!, 'fr')).toBe('Baïkonour');
	});
});

describe('a key that the endpoint does not give', () => {
	afterEach(() => vi.unstubAllGlobals());

	it('is not asked for again at each letter, but at once when the reader tries again', async () => {
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		env.PUBLIC_MEILI_URL = 'http://search.example';
		env.PUBLIC_MEILI_SEARCH_KEY = undefined;
		const fetch = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'));
		vi.stubGlobal('fetch', fetch);

		await expect(searchBodies('ce', 'en')).rejects.toThrow();
		await expect(searchBodies('cer', 'en')).rejects.toThrow();
		expect(fetch).toHaveBeenCalledTimes(1);

		endKeyHold();
		await expect(searchBodies('cer', 'en')).rejects.toThrow();
		expect(fetch).toHaveBeenCalledTimes(2);
	});
});
