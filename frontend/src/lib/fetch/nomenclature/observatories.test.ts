import { afterEach, describe, expect, it, vi } from 'vitest';
import { telescopesOf, fetchObservatories } from './observatories.ts';

const files: Record<string, Record<string, unknown>> = {};
vi.mock('#lib/fetch/bundle-cache.ts', () => ({
	fetchGzipBundle: async (url: string) => files[url.match(/observatories\/(\w+)\./)![1]] ?? {}
}));
afterEach(() => Object.keys(files).forEach((key) => delete files[key]));

const place = (name: string, rest = {}) => ({ name, type: 'telescope', ...rest });

describe('fetchObservatories', () => {
	it('lays the names of a language over the global ones', async () => {
		files.__global__ = { places: { a: place('A'), b: place('B') }, objects: { p: 'P', q: 'Q' } };
		files.fr = { places: { a: 'Ah' }, objects: { q: 'Qu' } };
		const index = (await fetchObservatories('fr'))!;
		expect([index.places.a.name, index.places.b.name]).toEqual(['Ah', 'B']);
		expect(index.objects).toEqual({ p: 'P', q: 'Qu' });
	});

	it('is null for an export without the index', async () => {
		expect(await fetchObservatories('fr')).toBeNull();
	});
});

it('lists the telescopes of a site from the largest', () => {
	const places = {
		small: place('Small', { parent: 'site', aperture_m: 1 }),
		unknown: place('Unknown', { parent: 'site' }),
		large: place('Large', { parent: 'site', aperture_m: 4 }),
		other: place('Other', { parent: 'elsewhere', aperture_m: 9 })
	};
	const index = { places, objects: {} } as unknown as Parameters<typeof telescopesOf>[0];
	expect(telescopesOf(index, 'site').map(([id]) => id)).toEqual(['large', 'small', 'unknown']);
});
