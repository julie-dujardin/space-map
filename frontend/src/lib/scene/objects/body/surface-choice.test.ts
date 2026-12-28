import { afterEach, describe, expect, it, vi } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { MAP_LIGHT } from '#lib/scene/objects/surface/photometry.ts';
import { mapLight, pickSurface, showsTerrain } from './surface-choice';

const chosen = vi.hoisted(() => ({ surfaceMaps: {} as Record<string, string> }));
vi.mock('#lib/scene/settings.svelte.ts', () => ({ sceneSettings: () => chosen }));

const best = { id: 'naif-499' };
const other = { id: 'naif-499_alt', distribution: 'site-only' as const };
const relief = {
	id: 'naif-499_displacement',
	map_type: 'elevation',
	kind: 'relief',
	name: 'elevation'
};
const pick = () => pickSurface('naif-499', [best, other], [relief])?.id;

describe('pickSurface', () => {
	afterEach(() => {
		chosen.surfaceMaps = {};
		configureHost({});
	});

	it('draws the best map with no choice made, and never a layer', () => {
		expect(pick()).toBe(best.id);
		expect(pickSurface('naif-499', [undefined], [relief])).toBeUndefined();
	});

	it('does not count the best map as a choice', () => {
		chosen.surfaceMaps = { 'naif-499': best.id };
		expect(pickSurface('naif-499', [best, other], [relief])).toEqual(best);
	});

	it('draws the map that the settings choose', () => {
		chosen.surfaceMaps = { 'naif-499': relief.id };
		expect(pick()).toBe(relief.id);
		expect(pickSurface('naif-499', [best, other], [relief])?.chosen).toBe(true);
	});

	it('goes back to the best map for a choice it does not know or may not serve', () => {
		chosen.surfaceMaps = { 'naif-499': 'gone' };
		expect(pick()).toBe(best.id);
		chosen.surfaceMaps = { 'naif-499': other.id };
		expect(pick()).toBe(best.id);
		configureHost({ textures: 'site-only' });
		expect(pick()).toBe(other.id);
	});

	it('draws a fallback only where the best map may not be served, also if it was chosen', () => {
		const albers = { id: 'naif-701', distribution: 'site-only' as const };
		const nasa = { id: 'naif-701_alt-nasa3d', fallback_only: true };
		const ariel = () => pickSurface('naif-701', [albers, nasa]);
		expect(ariel()).toEqual(nasa);
		chosen.surfaceMaps = { 'naif-701': nasa.id };
		expect(ariel()).toEqual(nasa);
		configureHost({ textures: 'site-only' });
		expect(ariel()).toEqual(albers);
	});

	describe('with a choice of its own', () => {
		const own = (choice?: string | null) =>
			pickSurface('naif-499', [best, other], [relief, gravity], choice)?.id;
		const gravity = { id: 'g', map_type: 'gravity', kind: 'fields', name: 'gravity-mars' };

		it('takes a type or an id', () => {
			expect(own('gravity')).toBe(gravity.id);
			expect(own(relief.id)).toBe(relief.id);
		});

		it('draws the best map for a type it does not have or may not serve', () => {
			expect(own('gravity-mars')).toBe(best.id);
			const barred = { ...gravity, distribution: 'site-only' as const };
			expect(pickSurface('naif-499', [best], [barred], 'gravity')).toEqual(best);
		});

		it('puts it before the settings, also where it is the best map', () => {
			chosen.surfaceMaps = { 'naif-499': relief.id };
			expect(own('gravity')).toBe(gravity.id);
			expect(own('hydrogen')).toBe(best.id);
			expect(own(null)).toBe(best.id);
			expect(own()).toBe(relief.id);
		});
	});
});

it('shows the terrain under the look and the height of the ground alone', () => {
	const layer = (kind: string) => ({ id: kind, map_type: kind, kind, name: kind });
	const shown = [undefined, {}, layer('visible'), relief];
	expect(shown.map((map) => showsTerrain(map))).toEqual(shown.map(() => true));
	const others = ['infrared', 'radar', 'composition', 'fields', 'historical', 'geology', 'new'];
	expect(others.map(layer).some((map) => showsTerrain(map))).toBe(false);
});

describe('mapLight', () => {
	it('lights a chosen map of data evenly, and holds a relief under the bloom', () => {
		expect(mapLight({ kind: 'geology', chosen: true })).toBe(MAP_LIGHT.even);
		expect(mapLight({ kind: 'relief', chosen: true })).toBe(MAP_LIGHT.held);
	});

	it('leaves the look of the ground to the Sun', () => {
		expect(mapLight(undefined)).toBe(MAP_LIGHT.sun);
		expect(mapLight({ chosen: true })).toBe(MAP_LIGHT.sun);
		expect(mapLight({ kind: 'visible', chosen: true })).toBe(MAP_LIGHT.sun);
	});
});
