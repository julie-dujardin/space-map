import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { configureHost } from '#lib/host.ts';
import {
	chosenMap,
	fetchMappedWorlds,
	fetchSurfaceMapTypes,
	mappedWorlds,
	type SurfaceMapEntry
} from './surface-maps';

const venus: SurfaceMapEntry[] = [
	{ id: 'naif-299', role: 'default', distribution: 'site-only' },
	{ id: 'naif-299_alt-usgs', role: 'alternate' },
	{ id: 'naif-299_layer-emissivity', role: 'layer', kind: 'fields', name: 'emissivity' }
];

describe('mappedWorlds', () => {
	afterEach(() => configureHost({}));

	it('offers what can take the place of the default', () => {
		configureHost({ textures: 'site-only' });
		const [world] = mappedWorlds({ 'naif-299': venus });
		expect(world.standard?.id).toBe('naif-299');
		expect(world.choices.map((map) => map.id)).toEqual([venus[1].id, venus[2].id]);
	});

	it('takes the best map this host may serve as the default', () => {
		const [world] = mappedWorlds({ 'naif-299': venus });
		expect(world.standard?.id).toBe('naif-299_alt-usgs');
		expect(world.choices.map((map) => map.id)).toEqual([venus[2].id]);
	});

	it('leaves out a world with one map', () => {
		expect(mappedWorlds({ 'naif-299': venus.slice(0, 2) })).toEqual([]);
	});

	it('takes a choice that is not offered as the default', () => {
		const [world] = mappedWorlds({ 'naif-299': venus });
		expect(chosenMap(world, { 'naif-299': 'naif-299' })).toBeUndefined();
		expect(chosenMap(world, { 'naif-299': venus[2].id })?.name).toBe('emissivity');
	});
});

describe('fetchSurfaceMapTypes', () => {
	const layer = (id: string, map_type: string, kind: string): SurfaceMapEntry => ({
		id,
		role: 'layer',
		map_type,
		kind,
		name: `${map_type}-of-${id}`
	});
	const index: Record<string, SurfaceMapEntry[]> = {
		moon: [
			{ id: 'moon', role: 'default' },
			layer('moon_layer-gravity', 'gravity', 'fields'),
			layer('moon_layer-new', 'crater-age', 'kind-of-a-newer-export'),
			layer('moon_displacement', 'elevation', 'relief')
		],
		mars: [
			{ id: 'mars', role: 'default' },
			layer('mars_layer-bouguer', 'bouguer-gravity', 'fields'),
			layer('mars_displacement', 'elevation', 'relief')
		],
		venus: [
			{ id: 'venus', role: 'default', distribution: 'site-only' },
			{ id: 'venus_alt-usgs', role: 'alternate' }
		],
		uranus: [
			{ id: 'uranus', role: 'default', distribution: 'non-commercial' },
			layer('uranus_layer-infrared', 'near-infrared', 'infrared')
		],
		pluto: [
			{ id: 'pluto', role: 'default' },
			{ ...layer('pluto_layer-methane', 'methane', 'composition'), distribution: 'non-commercial' }
		]
	};
	const types = async (bodyId?: string) =>
		(await fetchSurfaceMapTypes(bodyId)).map(({ type }) => type);
	const fetched = vi.fn(async () => Response.json(index));

	beforeAll(() => vi.stubGlobal('fetch', fetched));
	afterEach(() => configureHost({}));
	afterAll(() => vi.unstubAllGlobals());

	it('tries again after a failure', async () => {
		fetched.mockResolvedValueOnce(new Response(null, { status: 500 }));
		await expect(fetchSurfaceMapTypes()).rejects.toThrow('500');
		expect(await fetchSurfaceMapTypes('moon')).toContainEqual({ type: 'gravity', kind: 'fields' });
	});

	it('lists the types of one world by kind, an unknown kind last', async () => {
		expect(await types('moon')).toEqual(['elevation', 'gravity', 'crater-age']);
	});

	it('lists each type of all worlds once', async () => {
		expect(await types()).toEqual([
			'near-infrared',
			'elevation',
			'bouguer-gravity',
			'gravity',
			'crater-age'
		]);
	});

	it('has none for an unknown world, or one with stand-ins alone', async () => {
		expect(await types('nowhere')).toEqual([]);
		configureHost({ textures: 'site-only' });
		expect(await types('venus')).toEqual([]);
	});

	it('follows what the page may serve, with no second fetch', async () => {
		const before = fetched.mock.calls.length;
		expect(await types('pluto')).toEqual([]);
		expect((await fetchMappedWorlds()).map((world) => world.bodyId)).not.toContain('pluto');
		configureHost({ textures: 'non-commercial' });
		expect(await types('pluto')).toEqual(['methane']);
		expect((await fetchMappedWorlds()).map((world) => world.bodyId)).toContain('pluto');
		expect(fetched.mock.calls.length).toBe(before);
	});
	it('lists the open map of a world whose default may not be served', async () => {
		const uranus = async () =>
			(await fetchMappedWorlds()).find((world) => world.bodyId === 'uranus');
		expect(await types('uranus')).toEqual(['near-infrared']);
		expect((await uranus())?.standard).toBeUndefined();
		configureHost({ textures: 'non-commercial' });
		expect(await types('uranus')).toEqual(['near-infrared']);
		expect((await uranus())?.standard?.id).toBe('uranus');
	});
});
