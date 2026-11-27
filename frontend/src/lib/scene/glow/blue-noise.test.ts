import { describe, expect, it } from 'vitest';
import { BLUE_NOISE_SIZE, blueNoise, voidAndCluster } from './blue-noise';

describe('the blue noise of the jitter', () => {
	const tile = blueNoise();

	it('holds each value once, evenly from 0 to 1', () => {
		const n = BLUE_NOISE_SIZE ** 2;
		expect(tile).toHaveLength(n);
		const sorted = [...tile].sort((a, b) => a - b);
		sorted.forEach((x, i) => expect(x).toBeCloseTo((i + 0.5) / n, 6));
	});

	it('is the same tile on every page', () => {
		expect(blueNoise()).toBe(tile);
		expect(voidAndCluster(BLUE_NOISE_SIZE)).toEqual(tile);
	});

	it('has little light at coarse scales: 4 x 4 blocks vary far less than white noise', () => {
		let variance = 0;
		const blocks = BLUE_NOISE_SIZE / 4;
		for (let by = 0; by < blocks; by++) {
			for (let bx = 0; bx < blocks; bx++) {
				let sum = 0;
				for (let y = 0; y < 4; y++)
					for (let x = 0; x < 4; x++) sum += tile[(4 * by + y) * BLUE_NOISE_SIZE + 4 * bx + x];
				variance += (sum / 16 - 0.5) ** 2;
			}
		}
		const white = 1 / 12 / 16;
		expect(variance / blocks ** 2 / white).toBeLessThan(0.3);
	});
});
