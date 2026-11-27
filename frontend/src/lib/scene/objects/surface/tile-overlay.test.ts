import { afterEach, describe, expect, it, vi } from 'vitest';
import { configureHost } from '#lib/host.ts';
import type { BodyObjects, TilesBlock } from '#lib/scene/types.ts';
import { surfaceTilesEnabled, tilesServe } from './tile-overlay';

function body(tiles: Partial<TilesBlock> = {}, overlay?: { dead: boolean }): BodyObjects {
	const surfaceTiles = { id: 'naif-499', tile_size: 1024, max_level: 6, version: 'v', ...tiles };
	return { surfaceTiles, tileOverlay: overlay && { chain: overlay } } as unknown as BodyObjects;
}

describe('tilesServe', () => {
	afterEach(() => configureHost({}));

	it('is false where the host names no tile URL, so the tiers load as before', () => {
		configureHost({});
		expect(tilesServe(body())).toBe(false);
	});

	it('is true once the host names one', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org/' });
		expect(tilesServe(body())).toBe(true);
	});

	it('is false for a pyramid that adds no level to the low tier', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		expect(tilesServe(body({ max_level: 0 }))).toBe(false);
	});

	it('is false for a body drawn as a shape model, which takes the largest tier', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		expect(tilesServe({ ...body(), model: {} } as unknown as BodyObjects)).toBe(false);
	});

	it('is false after the tile host failed the pyramid', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		expect(tilesServe(body({}, { dead: true }))).toBe(false);
	});
});

describe('surfaceTilesEnabled', () => {
	afterEach(() => {
		configureHost({});
		vi.unstubAllGlobals();
	});

	it('is false on a device short of memory, which holds no tile windows', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		vi.stubGlobal('navigator', { deviceMemory: 4 });
		expect(surfaceTilesEnabled()).toBe(false);
	});

	it('is true with a tile host on a device that has the memory', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		vi.stubGlobal('navigator', { deviceMemory: 8 });
		expect(surfaceTilesEnabled()).toBe(true);
	});
});
