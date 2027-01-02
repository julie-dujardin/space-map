import { RGBAFormat, SRGBColorSpace, Texture, UnsignedByteType, Vector3 } from 'three';
import type { WebGLRenderer } from 'three';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TileRefused } from '#lib/fetch/tile-fetch.ts';
import { configureHost } from '#lib/host.ts';
import type { TilesBlock } from '#lib/scene/types.ts';
import {
	type LoadedTile,
	type TileKind,
	chainSettled,
	createChain,
	updateChain
} from './tile-chain';

const TILES = { id: 'naif-301', tile_size: 4, max_level: 12, version: 'v' } as TilesBlock;
/** The same, with a patch of finer tiles over the whole map. */
const PATCHED = {
	...TILES,
	patches: [{ id: 'p', max_level: 15, x: [0, 65_535], y: [0, 32_767], version: 'p' }]
} as unknown as TilesBlock;
const RENDERER = {
	copyTextureToTexture: () => {},
	capabilities: { getMaxAnisotropy: () => 1 },
	extensions: { has: () => true },
	properties: { has: () => true }
} as unknown as WebGLRenderer;

/** A chain of `count` windows over a host whose tiles the test lets through. */
function scene(count: number, extra: Partial<TileKind> = {}, tiles = TILES) {
	const asked: { url: string; give: () => void; refuse: (err: Error) => void }[] = [];
	const live = { tiles: 0 };
	const kind: TileKind = {
		format: RGBAFormat,
		type: UnsignedByteType,
		colorSpace: SRGBColorSpace,
		load: (url, signal) =>
			new Promise<LoadedTile>((resolve, reject) => {
				signal.addEventListener('abort', () => reject(new DOMException('', 'AbortError')));
				const give = () => {
					live.tiles++;
					resolve({ texture: new Texture(), release: () => live.tiles-- });
				};
				asked.push({ url, give, refuse: reject });
			}),
		...extra
	};
	const chain = createChain(kind, tiles === PATCHED);
	const view = { level: 5, lon: 0.01, frame: undefined as number | undefined };
	const frame = async (ms = 16) => {
		await vi.advanceTimersByTimeAsync(ms);
		const over = new Vector3(-Math.cos(view.lon), 0.01, Math.sin(view.lon)).normalize();
		updateChain(chain, tiles, count, view.level, over, 1, 1, view.frame, RENDERER, () => {});
	};
	/** Frames in which every tile asked for comes. */
	const load = async (frames = 200) => {
		for (let i = 0; i < frames; i++) {
			for (const { give } of asked.splice(0)) give();
			await frame();
		}
	};
	const windows = () => chain.store!.windows;
	const full = () => windows().filter((win) => win.shown.every((shown) => shown === 1));
	const levels = (wins = windows()) => wins.map((win) => win.level);
	return { chain, kind, asked, live, view, frame, load, windows, full, levels };
}

/** One tile of `level` along the equator, in radians. */
const tileRad = (level: number) => (2 * Math.PI) / (2 << level);

describe('updateChain', () => {
	beforeEach(() => {
		vi.useFakeTimers();
		configureHost({ tilesUrl: 'https://tiles.example.org' });
	});
	afterEach(() => {
		vi.useRealTimers();
		configureHost({});
	});

	it('fades its tiles in, and is at rest after that', async () => {
		const s = scene(2);
		await s.frame();
		expect(chainSettled(s.chain, TILES)).toBe(false);
		await s.load();
		expect(s.levels(s.full())).toEqual([5, 4]);
		expect(chainSettled(s.chain, TILES)).toBe(true);
		expect(s.live.tiles).toBe(0);
	});

	it('keeps the best old window through a jump of levels, until a finer one is in', async () => {
		const s = scene(3);
		await s.load();
		s.view.level = 10;
		for (let i = 0; i < 100; i++) await s.frame();
		expect(s.levels(s.full())).toEqual([5]);
		expect(s.levels()).toEqual([10, 9, 8, 5]);
		await s.load();
		expect(s.levels(s.full())).toEqual([10, 9, 8]);
		expect(s.windows()).toHaveLength(3);
		expect(chainSettled(s.chain, TILES)).toBe(true);
	});

	it('is never without a whole window while the level climbs ahead of the tiles', async () => {
		const s = scene(2);
		await s.load();
		for (let level = 6; level <= 12; level++) {
			s.view.level = level;
			for (let i = 0; i < 40; i++) {
				await s.frame();
				if (i % 10 === 0) s.asked.shift()?.give();
				expect(s.full().length).toBeGreaterThan(0);
			}
		}
		await s.load();
		expect(s.levels(s.full())).toEqual([12, 11]);
	});

	it('hands each level over from the map to a cap', async () => {
		const s = scene(3);
		await s.load();
		const north = new Vector3(-0.3, 0.95, 0).normalize();
		for (let i = 0; i < 400; i++) {
			for (const { give } of s.asked.splice(0)) give();
			await vi.advanceTimersByTimeAsync(16);
			updateChain(s.chain, TILES, 3, 5, north, 1, 1, undefined, RENDERER, () => {});
			expect(s.full().length).toBeGreaterThan(0);
		}
		expect(s.windows().every((win) => win.chart === 1)).toBe(true);
	});

	it('moves a window once its next line of tiles is in', async () => {
		const s = scene(1);
		await s.load();
		const before = s.windows()[0].placement;
		s.view.lon += tileRad(5);
		for (let i = 0; i < 60; i++) await s.frame();
		expect(s.windows()[0].placement).toBe(before);
		expect(s.full()).toHaveLength(1);
		await s.load();
		expect(s.windows()[0].placement).not.toBe(before);
		expect(s.full()).toHaveLength(1);
		expect(s.live.tiles).toBe(0);
	});

	it('moves a window at once where the camera leaves it behind', async () => {
		const s = scene(1);
		await s.load();
		const before = s.windows()[0].placement;
		s.view.lon += 3 * tileRad(5);
		await s.frame();
		expect(s.windows()[0].placement).not.toBe(before);
	});

	it('draws the tiles of the last frame until those of the next are in', async () => {
		const s = scene(1);
		s.view.frame = 1;
		await s.load();
		s.view.frame = 2;
		for (let i = 0; i < 20; i++) await s.frame();
		expect(s.full()).toHaveLength(1);
		expect(chainSettled(s.chain, TILES)).toBe(false);
		await s.load();
		expect(s.windows()[0].holds.every((tile) => tile?.key.startsWith('2/'))).toBe(true);
	});

	it('blanks the tiles of a snapshot when another is due', async () => {
		const s = scene(1, { snapshots: true });
		s.view.frame = 1;
		await s.load();
		s.view.frame = 2;
		await s.frame();
		expect(s.windows()[0].holds.some(Boolean)).toBe(false);
	});

	it('draws windows of other texels once they are as fine as those it has', async () => {
		const s = scene(2);
		await s.load();
		const store = s.chain.store;
		s.chain.kind = { ...s.kind, format: 1 as never };
		for (let i = 0; i < 20; i++) await s.frame();
		expect(s.chain.store).toBe(store);
		expect(s.full()).toHaveLength(2);
		await s.load();
		expect(s.chain.store?.kind).toBe(s.chain.kind);
		expect(s.full()).toHaveLength(2);
	});

	it('keeps the tiles of a window that is not whole until other texels are in', async () => {
		const s = scene(1);
		await s.frame();
		s.asked.shift()!.give();
		for (let i = 0; i < 40; i++) await s.frame();
		const held = () => s.windows().flatMap((win) => win.holds.filter(Boolean)).length;
		expect(held()).toBe(1);
		s.chain.kind = { ...s.kind, format: 1 as never };
		for (let i = 0; i < 20; i++) await s.frame();
		expect(held()).toBe(1);
		await s.load();
		expect(s.chain.store?.kind).toBe(s.chain.kind);
		expect(s.full()).toHaveLength(1);
	});

	it('keeps the window of the level in view when a spread chain steps past it', async () => {
		const s = scene(2, {}, PATCHED);
		s.view.level = 15;
		await s.load();
		expect(s.levels(s.full())).toEqual([14, 12]);
		s.view.level = 14;
		for (let i = 0; i < 20; i++) await s.frame();
		expect(s.levels(s.full())).toEqual([14, 12]);
		await s.load();
		expect(s.levels(s.full())).toEqual([13, 12]);
	});

	it('drops a tile whose decode outlives its time limit and its window', async () => {
		const gives: (() => void)[] = [];
		let released = 0;
		const s = scene(1, {
			load: () =>
				new Promise((resolve) => {
					gives.push(() => resolve({ texture: new Texture(), release: () => released++ }));
				})
		});
		await s.frame();
		const late = gives.splice(0);
		await s.frame(31_000);
		s.view.lon += 3 * tileRad(5);
		await s.frame();
		for (const give of late) give();
		await s.frame();
		const held = s.windows().flatMap((win) => win.holds.filter(Boolean)).length;
		expect(released).toBe(late.length);
		expect(held).toBeLessThan(late.length);
	});

	it('blanks a tile of the last frame where the host refuses the next', async () => {
		const s = scene(1);
		s.view.frame = 1;
		await s.load();
		s.view.frame = 2;
		await s.frame();
		s.asked.shift()!.refuse(new TileRefused(404));
		for (let i = 0; i < 3; i++) await s.frame();
		expect(s.windows()[0].holds.filter(Boolean)).toHaveLength(15);
	});

	it('asks again for tiles that a lost link did not bring', async () => {
		const s = scene(1);
		await s.load();
		s.view.level = 6;
		await s.frame();
		for (const { refuse } of s.asked.splice(0)) refuse(new TypeError('network'));
		await s.frame();
		expect(s.chain.dead).toBe(false);
		await s.load(400);
		expect(s.levels(s.full())).toEqual([6]);
	});

	it('gives a host up that refuses tiles', async () => {
		const s = scene(1);
		await s.load();
		s.view.level = 6;
		await s.frame();
		for (const { refuse } of s.asked.splice(0)) refuse(new TileRefused(404));
		await s.frame();
		expect(s.chain.dead).toBe(true);
	});

	it('gives a host up that never answers, at the second time-out', async () => {
		const s = scene(1);
		for (let i = 0; i < 40; i++) await s.frame(1000);
		expect(s.chain.dead).toBe(false);
		for (let i = 0; i < 120; i++) await s.frame(1000);
		expect(s.chain.dead).toBe(true);
	});
});
