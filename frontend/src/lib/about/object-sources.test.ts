/** Each source key of the about page's objects resolves to a named link. */

import { describe, expect, it } from 'vitest';
import { hasUncountedWorks, namedSources, objectCount, sourceLinks } from './object-sources';
import type { ObjectKind } from './data-payload';
import type { ExtrasolarCredit } from '#lib/fetch/extrasolar/files.ts';

describe('sourceLinks', () => {
	it('links the mass and size sources that `entry_sources` counts', () => {
		const keys = [
			'pck',
			'jpl-satellite-physical',
			'sbdb',
			'ssodnet',
			'nsdb',
			'johnston',
			'wikidata'
		];
		for (const key of keys) {
			const links = sourceLinks(key);
			expect(links.length, key).toBeGreaterThan(0);
			for (const link of links) expect(link.url, key).toMatch(/^https:\/\//);
		}
	});

	it("names JPL's satellite table and SsODNet", () => {
		expect(sourceLinks('jpl-satellite-physical')).toEqual([
			{
				label: 'JPL Planetary Satellite Physical Parameters',
				url: 'https://ssd.jpl.nasa.gov/sats/phys_par/'
			}
		]);
		expect(sourceLinks('ssodnet')).toEqual([
			{ label: 'SsODNet', url: 'https://ssp.imcce.fr/webservices/ssodnet/' }
		]);
	});
});

describe('the catalogues of the star panels', () => {
	const gaia: ExtrasolarCredit = {
		name: 'Gaia Data Release 4',
		kind: 'catalogue',
		organisation: 'ESA',
		source: 'https://www.cosmos.esa.int/web/gaia/dr4'
	};

	it('link to the page of their credit', () => {
		expect(sourceLinks('gaia-dr4', [gaia])[0].url).toBe(gaia.source);
		expect(sourceLinks('star-systems', [gaia])[0].url).toBeUndefined();
	});
});

describe('hasUncountedWorks', () => {
	it('is true for a kind that papers feed', () => {
		const kind = { id: 'galaxy', count: 9, size_bytes: 0 };
		const papers = { key: 'literature', objects: 3 };
		expect(hasUncountedWorks({ ...kind, sources: [papers] })).toBe(true);
		expect(hasUncountedWorks({ ...kind, sources: [] })).toBe(false);
		expect(namedSources([papers])).toEqual([]);
	});
});

describe('namedSources', () => {
	it('lists the keys of one name once, by the largest', () => {
		const sources = [
			{ key: 'ssodnet', objects: 9 },
			{ key: 'orbit:sbdb', objects: 8 },
			{ key: 'taxonomy:ssodnet', objects: 7 },
			{ key: 'sbdb', objects: 6 }
		];
		expect(namedSources(sources).map(({ source }) => source.key)).toEqual([
			'ssodnet',
			'orbit:sbdb',
			'sbdb'
		]);
	});
});

describe('objectCount', () => {
	const kind = (id: string, sources: Record<string, number>): ObjectKind => ({
		id,
		count: 0,
		size_bytes: 0,
		localized: {},
		sources: Object.entries(sources).map(([key, objects]) => ({ key, objects }))
	});
	const kinds = [
		kind('star', { 'gaia-dr4': 100, 'gaia-dr4-nss': 10 }),
		kind('planet', { 'gaia-dr4': 5 })
	];

	it('adds up the kinds and keeps the largest key of each', () => {
		expect(objectCount(kinds, ['gaia-dr4', 'gaia-dr4-nss'])).toBe(105);
	});

	it('leaves out a kind that is part of another', () => {
		const dwarfs = { ...kind('white_dwarf', { 'gaia-dr4': 7 }), part_of: ['star'] };
		expect(objectCount([...kinds, dwarfs], ['gaia-dr4'])).toBe(105);
	});

	it('is null for keys that feed nothing', () => {
		expect(objectCount(kinds, ['simbad'])).toBeNull();
	});
});
