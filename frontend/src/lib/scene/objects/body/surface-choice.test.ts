import { afterEach, describe, expect, it, vi } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { pickSurface, showsTerrain } from './surface-choice';

const chosen = vi.hoisted(() => ({ surfaceMaps: {} as Record<string, string> }));
vi.mock('#lib/scene/settings.svelte.ts', () => ({ sceneSettings: () => chosen }));

const best = { id: 'naif-499' };
const other = { id: 'naif-499_alt', distribution: 'site-only' as const };
const relief = { id: 'naif-499_displacement', kind: 'relief', name: 'elevation' };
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
});

it('shows the terrain under the look and the height of the ground alone', () => {
	const layer = (kind: string) => ({ id: kind, kind, name: kind });
	const shown = [undefined, {}, layer('visible'), relief];
	expect(shown.map((map) => showsTerrain(map))).toEqual(shown.map(() => true));
	const others = ['infrared', 'radar', 'composition', 'fields', 'historical', 'geology', 'new'];
	expect(others.map(layer).some((map) => showsTerrain(map))).toBe(false);
});
