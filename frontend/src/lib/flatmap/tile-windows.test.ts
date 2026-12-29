import { deflateSync } from 'node:zlib';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { MAP } from '#lib/scene/lod/tile-window.ts';
import type { TilePatch, TilesBlock } from '#lib/scene/types.ts';
import { LayerTiles } from './tile-windows';

const { acquireBitmap } = vi.hoisted(() => ({
	acquireBitmap: vi.fn<(url: string) => Promise<null>>(async () => null)
}));
vi.mock('./texture-cache', () => ({ acquireBitmap, releaseBitmap: vi.fn() }));

/** A sparse pyramid leaves its ocean to the ocean colour. */
describe('LayerTiles of a sparse pyramid', () => {
	afterEach(() => {
		configureHost({});
		vi.unstubAllGlobals();
		acquireBitmap.mockClear();
	});

	it('paints a tile it left out and fetches only the one it has', async () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		// Level 1 of the map is 4 × 2 tiles: only (1, 0) exists.
		vi.stubGlobal('fetch', async () => new Response(deflateSync(Uint8Array.of(0x40))));
		const block = {
			id: 'sparse-test',
			tile_size: 4,
			max_level: 1,
			version: 'v',
			frames: 4,
			ocean: [13, 25, 38]
		} as TilesBlock;
		const changed = vi.fn();
		const tiles = new LayerTiles(block, changed, () => false);
		const spec = { chart: MAP, level: 1, x0: 0, y0: 0, width: 8, height: 4 } as const;
		tiles.plan([{ ...spec, inner: [0, 0, 7, 3] }], 'pixels', 2);
		await vi.waitFor(() => expect(changed).toHaveBeenCalledTimes(2));

		const [win] = tiles.rasters();
		expect([...win.data.subarray(0, 4)]).toEqual([13, 25, 38, 255]);
		expect([...win.data.subarray((3 * 8 + 3) * 4, (3 * 8 + 4) * 4)]).toEqual([13, 25, 38, 255]);
		expect([...win.data.subarray(4 * 4, 5 * 4)]).toEqual([0, 0, 0, 0]);
		expect(acquireBitmap).toHaveBeenCalledOnce();
		expect(acquireBitmap.mock.calls[0][0]).toBe(
			'https://tiles.example.org/v1/tiles/sparse-test/02/1/1/0.webp?v=v'
		);
	});
});

describe('LayerTiles.patches', () => {
	afterEach(() => {
		configureHost({});
		acquireBitmap.mockResolvedValue(null);
	});

	it('are those of the tiles that are in, and none once the windows are gone', async () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		const site = { id: 'site', version: 's', max_level: 2, x: [1, 1], y: [0, 0] } as TilePatch;
		const far = { ...site, id: 'far', x: [6, 6] } as TilePatch;
		const block = { id: 'p', tile_size: 4, max_level: 1, version: 'v', patches: [site, far] };
		acquireBitmap.mockResolvedValue({ bitmap: { width: 0, height: 0 }, key: '' } as never);
		const tiles = new LayerTiles(block as unknown as TilesBlock, vi.fn(), () => false);
		const spec = { chart: MAP, level: 2, x0: 0, y0: 0, width: 8, height: 4 } as const;
		tiles.plan([{ ...spec, inner: [0, 0, 7, 3] }], 'pixels', undefined);
		expect(tiles.patches()).toEqual([]);
		await vi.waitFor(() => expect(tiles.patches()).toEqual([site]));
		tiles.clear();
		expect(tiles.patches()).toEqual([]);
	});
});
