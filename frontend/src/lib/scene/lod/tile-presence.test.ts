import { deflateSync } from 'node:zlib';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { configureHost } from '#lib/host.ts';
import type { TilesBlock } from '#lib/scene/types.ts';
import { presenceFromBits, tilePresence } from './tile-presence';
import { MAP, NORTH, chartColumns, chartRows } from './tile-window';

/** Packed bits as `presence.bin` holds them, set at `tiles` of `level`. */
function packed(chart: typeof MAP | typeof NORTH, level: number, tiles: [number, number][]) {
	const columns = chartColumns(chart, level);
	const bits = new Uint8Array((columns * chartRows(chart, level)) / 8);
	for (const [x, y] of tiles) {
		const i = y * columns + x;
		bits[i >> 3] |= 0x80 >> (i & 7);
	}
	return bits;
}

describe('presenceFromBits', () => {
	it('reads tile (x, y) of the finest level at bit y·columns + x, high bit first', () => {
		const presence = presenceFromBits(packed(MAP, 3, [[9, 5]]), MAP, 3);
		expect(presence.has(3, 9, 5)).toBe(true);
		expect(presence.has(3, 8, 5)).toBe(false);
		expect(presence.has(3, 9, 4)).toBe(false);
	});

	it('has a coarse tile where one of the tiles under it exists', () => {
		const presence = presenceFromBits(packed(MAP, 3, [[9, 5]]), MAP, 3);
		expect(presence.has(2, 4, 2)).toBe(true);
		expect(presence.has(2, 5, 2)).toBe(false);
		expect(presence.has(1, 2, 1)).toBe(true);
		expect(presence.has(0, 1, 0)).toBe(true);
		expect(presence.has(0, 0, 0)).toBe(false);
	});

	it('reduces a cap down to its one tile of level 1', () => {
		const presence = presenceFromBits(packed(NORTH, 4, [[7, 0]]), NORTH, 4);
		expect(presence.has(4, 7, 0)).toBe(true);
		expect(presence.has(3, 3, 0)).toBe(true);
		expect(presence.has(3, 0, 3)).toBe(false);
		expect(presence.has(1, 0, 0)).toBe(true);
	});

	it('leaves the levels past its own to the patches', () => {
		const presence = presenceFromBits(packed(MAP, 2, []), MAP, 2);
		expect(presence.has(2, 0, 0)).toBe(false);
		expect(presence.has(5, 0, 0)).toBe(true);
	});
});

describe('tilePresence', () => {
	const sparse: TilesBlock = {
		id: 'naif-399',
		tile_size: 1024,
		max_level: 3,
		version: 'v1',
		frames: 4,
		ocean: [24, 53, 78]
	} as TilesBlock;

	afterEach(() => {
		configureHost({});
		vi.unstubAllGlobals();
	});

	it('has every tile of a dense pyramid without a fetch', () => {
		const fetch = vi.fn();
		vi.stubGlobal('fetch', fetch);
		const load = tilePresence({ ...sparse, ocean: undefined }, MAP, 1);
		expect(load.settled?.has(3, 0, 0)).toBe(true);
		expect(fetch).not.toHaveBeenCalled();
	});

	it('inflates the list of the frame and cap, under the pyramid version', async () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		const body = deflateSync(packed(NORTH, 3, [[1, 2]]));
		const fetch = vi.fn(async () => new Response(body));
		vi.stubGlobal('fetch', fetch);
		const load = tilePresence(sparse, NORTH, 2);
		expect(load.settled).toBeUndefined();
		const presence = await load.promise;
		expect(fetch).toHaveBeenCalledWith(
			'https://tiles.example.org/v1/tiles/naif-399/02/north/presence.bin?v=v1'
		);
		expect(presence.has(3, 1, 2)).toBe(true);
		expect(presence.has(3, 2, 1)).toBe(false);
		expect(load.settled).toBe(presence);
		expect(tilePresence(sparse, NORTH, 2)).toBe(load);
	});

	it('settles on null when the list cannot be read', async () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		vi.stubGlobal('fetch', async () => new Response(null, { status: 404 }));
		const load = tilePresence(sparse, MAP, 3);
		await expect(load.promise).rejects.toThrow('presence 404');
		expect(load.settled).toBeNull();
	});
});
