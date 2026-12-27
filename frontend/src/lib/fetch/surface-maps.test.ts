import { afterEach, describe, expect, it } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { chosenMap, mappedWorlds, type SurfaceMapEntry } from './surface-maps';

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
