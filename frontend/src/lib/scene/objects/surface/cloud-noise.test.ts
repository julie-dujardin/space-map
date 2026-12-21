import { describe, expect, it } from 'vitest';
import { NOISE_TABLE, cloudValue } from './cloud-noise';

describe('the normal-score table', () => {
	it('rises over both tails of the normal distribution', () => {
		const { scores, lo, span, detailMean } = NOISE_TABLE;
		expect(scores).toHaveLength(256);
		for (let i = 1; i < scores.length; i++) expect(scores[i]).toBeGreaterThanOrEqual(scores[i - 1]);
		expect(scores[0]).toBe(-3.5);
		expect(scores[scores.length - 1]).toBe(3.5);
		expect(lo).toBeGreaterThan(0);
		expect(lo + span).toBeLessThanOrEqual(1);
		expect(detailMean).toBeGreaterThan(0);
		expect(detailMean).toBeLessThan(1);
	});
});

describe('cloudValue', () => {
	it('stays inside 0 to 1 for any texel', () => {
		for (const r of [0, 0.5, 1]) {
			for (const g of [0, 1]) {
				for (const a of [0, 1]) {
					const v = cloudValue(r, g, g, a);
					expect(v).toBeGreaterThanOrEqual(0);
					expect(v).toBeLessThanOrEqual(1);
				}
			}
		}
	});
});
