import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { cloudTilesServe } from './cloud-tiles';
import type { CloudNode } from './clouds';

const tiles = { id: 'naif-399_clouds', tile_size: 1024, max_level: 3, version: 'v' };
const node = (since = '2026121000') => ({ tiles: { ...tiles, since } }) as unknown as CloudNode;
const redraw = () => {};

describe('cloudTilesServe', () => {
	beforeEach(() => {
		vi.useFakeTimers();
		configureHost({ tilesUrl: 'https://tiles.example.org' });
	});
	afterEach(() => {
		configureHost({});
		vi.useRealTimers();
	});

	it('serves the first snapshot at once', () => {
		expect(cloudTilesServe(node(), '2026121003', 0, redraw)).toBe(true);
	});

	it('leaves snapshots from before the tiles to the tiers', () => {
		expect(cloudTilesServe(node(), '2026120921', 0, redraw)).toBe(false);
	});

	it('serves the next snapshot at once when the clock runs slowly', () => {
		const clouds = node();
		cloudTilesServe(clouds, '2026121003', 0, redraw);
		expect(cloudTilesServe(clouds, '2026121006', 60_000, redraw)).toBe(true);
	});

	it('waits out a time-lapse, and asks for a redraw at its end', () => {
		const clouds = node();
		const invalidate = vi.fn();
		cloudTilesServe(clouds, '2026121003', 0, invalidate);
		expect(cloudTilesServe(clouds, '2026121006', 1000, invalidate)).toBe(false);
		expect(cloudTilesServe(clouds, '2026121006', 3000, invalidate)).toBe(false);
		vi.advanceTimersByTime(5000);
		expect(invalidate).toHaveBeenCalledOnce();
		expect(cloudTilesServe(clouds, '2026121006', 6000, invalidate)).toBe(true);
	});

	it('stops once the tile host has failed', () => {
		const clouds = Object.assign(node(), { tileChain: { dead: true } });
		expect(cloudTilesServe(clouds, '2026121003', 0, redraw)).toBe(false);
	});
});
