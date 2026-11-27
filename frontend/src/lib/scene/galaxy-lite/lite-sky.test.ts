import { describe, expect, it } from 'vitest';
import {
	LOOK_GAIN_MAG,
	LOOK_SATURATION,
	aboveness,
	lookGain,
	lookSaturation,
	lookTuning,
	lookYoungGain,
	modelDustShare,
	outsideness,
	volumeDustShare
} from './lite-sky';

describe('the look by place', () => {
	it('is none at the Sun, so the join with the skybox holds', () => {
		expect(outsideness([0, 0, 0])).toBe(0);
		expect(lookGain([0, 0, 0])).toBe(1);
		expect(lookSaturation([0, 0, 0])).toBe(1);
		expect(lookYoungGain([0, 0, 0])).toEqual([1, 1]);
	});

	it("is the volume glow's at the Sun: plain curve, no balance, no lift", () => {
		const sun = lookTuning([0, 0, 0], true, true);
		expect(sun.curve).toBe(0);
		expect([sun.saturation, sun.dustGain, sun.youngGain, sun.hiiGain]).toEqual([1, 1, 1, 1]);
		expect(lookTuning([8277, 0, 40_000], true, true).curve).toBe(1);
	});

	it('is plain everywhere without the photo look', () => {
		const far = lookTuning([8277, 0, 40_000], false, true);
		expect(far.curve).toBe(0);
		expect([far.saturation, far.dustGain, far.youngGain, far.hiiGain]).toEqual([1, 1, 1, 1]);
		expect(far.modelDust).toBe(1);
	});

	it('is whole far above the disc and far past its edge', () => {
		expect(outsideness([8277, 0, 40_000])).toBe(1);
		expect(outsideness([8277, -40_000, 0])).toBe(1);
		expect(lookGain([8277, 0, 40_000])).toBeCloseTo(10 ** (0.4 * LOOK_GAIN_MAG));
		expect(lookSaturation([8277, -40_000, 0])).toBe(LOOK_SATURATION);
	});

	it('lifts the young layer only from above, never edge-on', () => {
		expect(aboveness([8277, -40_000, 0])).toBe(0);
		expect(lookYoungGain([8277, -40_000, 0])).toEqual([1, 1]);
		expect(lookYoungGain([8277, 0, 40_000])[0]).toBeGreaterThan(1);
	});

	it('rises without a step', () => {
		let last = 1;
		for (let z = 0; z <= 6000; z += 100) {
			const g = lookGain([0, 0, z]);
			expect(g).toBeGreaterThanOrEqual(last);
			expect(g / last).toBeLessThan(1.3);
			last = g;
		}
	});
});

describe('the dust by place', () => {
	it("is the nest's near the Sun and the model's far from it", () => {
		expect(modelDustShare([0, 0, 0])).toBe(0);
		expect(modelDustShare([500, 0, 0])).toBe(0);
		expect(modelDustShare([0, 0, 10_000])).toBe(1);
		const mid = modelDustShare([2500, 0, 0]);
		expect(mid).toBeGreaterThan(0);
		expect(mid).toBeLessThan(1);
	});
});

describe('the local volume by place', () => {
	it('holds past where the maps give way, and is gone from far', () => {
		expect(volumeDustShare([0, 0, 0])).toBe(1);
		expect(volumeDustShare([0, 0, 1_500])).toBe(1);
		expect(modelDustShare([0, 0, 1_500])).toBeGreaterThan(0);
		expect(volumeDustShare([0, 0, 8_000])).toBe(0);
		const mid = volumeDustShare([3_500, 0, 0]);
		expect(mid).toBeGreaterThan(0);
		expect(mid).toBeLessThan(1);
	});
});
