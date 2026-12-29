import { beforeEach, describe, expect, it, vi } from 'vitest';

/** What the fake catalogue answers: a semi-major axis about the Sun, `null`
 *  for a body with no orbit, nothing for a bundle that does not load. */
const bundles = new Map<string, number | null>();

vi.mock('#lib/fetch/objects/object-data.ts', () => ({
	fetchObjectDetail: vi.fn(async (id: string) => {
		const a = bundles.get(id);
		if (a === undefined) throw new Error(`no bundle for ${id}`);
		const orbit = { epoch_jd: 2451545, e: 0, i: 0, om: 0, w: 0, ma: 0, n: 0.2, a };
		return {
			global: {
				name: `Name of ${id}`,
				type: 'asteroid',
				coverage: { windows: [[null, null]] },
				sbdb: { diameter: 900 },
				...(a === null ? {} : { orbit: { ...orbit, scale: 'sun', parent_id: 'naif-10' } })
			},
			localized: null
		};
	})
}));
vi.mock('#lib/fetch/groups/solar-system-map.ts', () => ({
	fetchSolarSystemMap: async () => ({ objects: [], belts: [] })
}));
vi.mock('#lib/fetch/atmospheres.ts', async (original) => ({
	...(await original<typeof import('#lib/fetch/atmospheres.ts')>()),
	loadAtmospheres: async () => {}
}));
vi.mock('#lib/fetch/systems-global.ts', async (original) => ({
	...(await original<typeof import('#lib/fetch/systems-global.ts')>()),
	loadSystemsGlobal: async () => {}
}));
vi.mock('#lib/fetch/position/labels.ts', () => ({ fetchLabels: async () => new Map() }));

const { fetchSubwayCatalogue } = await import('./subway-bodies');
const { fetchObjectDetail } = await import('#lib/fetch/objects/object-data.ts');

beforeEach(() => {
	bundles.clear();
	bundles.set('naif-10', null);
	vi.spyOn(console, 'warn').mockImplementation(() => {});
	vi.spyOn(console, 'debug').mockImplementation(() => {});
});

describe('fetchSubwayCatalogue', () => {
	it('reads again a body whose bundle did not load, and keeps the whole catalogue', async () => {
		const ids = ['spkid-1', 'spkid-2'];
		bundles.set('spkid-1', 2.7);
		const first = await fetchSubwayCatalogue(ids);
		expect(first.partial).toBe(true);
		expect([...first.bodies.keys()]).toEqual(['naif-10', 'spkid-1']);

		bundles.set('spkid-2', 3.1);
		const second = await fetchSubwayCatalogue(ids);
		expect(second.partial).toBe(false);
		expect(second.bodies.has('spkid-2')).toBe(true);

		vi.mocked(fetchObjectDetail).mockClear();
		expect(await fetchSubwayCatalogue(ids)).toBe(second);
		expect(fetchObjectDetail).not.toHaveBeenCalled();
	});

	it('is whole without a body that has no orbit, and names it', async () => {
		bundles.set('spkid-3', null);
		const catalogue = await fetchSubwayCatalogue(['spkid-3']);
		expect(catalogue.partial).toBe(false);
		expect(catalogue.bodies.has('spkid-3')).toBe(false);
		expect(catalogue.names.get('spkid-3')).toBe('Name of spkid-3');
	});
});
