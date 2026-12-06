import { describe, expect, it } from 'vitest';
import { meteredExposure } from './auto-exposure';
import {
	DAY_EXPOSURE,
	NIGHT_EXPOSURE,
	SUN_ILLUMINANCE_LX,
	SUN_LUMINANCE,
	illuminanceOfMagnitude,
	magnitudeOfIlluminance,
	starDiscLuminance
} from './units';
import { SUN_ABS_G } from '#lib/constants.ts';

/** A frame of `n` cells: the share `lit` at `luminance`, the rest black. */
function frame(n: number, lit: number, luminance: number): Float32Array {
	const cells = new Float32Array(n);
	cells.fill(luminance, 0, Math.round(n * lit));
	return cells;
}

/** Luminance of a white sunlit surface at 1 AU. */
const SUNLIT = SUN_ILLUMINANCE_LX / Math.PI;

describe('units', () => {
	it('gives the Sun from 1 AU the illuminance of sunlight', () => {
		expect(illuminanceOfMagnitude(-26.89)).toBeCloseTo(SUN_ILLUMINANCE_LX, -3);
		expect(illuminanceOfMagnitude(0) / illuminanceOfMagnitude(5)).toBeCloseTo(100, 9);
		expect(magnitudeOfIlluminance(illuminanceOfMagnitude(3.2))).toBeCloseTo(3.2, 12);
	});

	it("gives the Sun's disc its luminance from its magnitude and radius", () => {
		expect(starDiscLuminance(SUN_ABS_G, 695_700) / SUN_LUMINANCE).toBeCloseTo(1, 12);
	});

	it('puts the night sky about 20 stops over a sunlit surface', () => {
		expect(SUN_LUMINANCE).toBeGreaterThan(1.9e9);
		expect(SUN_LUMINANCE).toBeLessThan(2e9);
		const stops = Math.log2(NIGHT_EXPOSURE / DAY_EXPOSURE);
		expect(stops).toBeGreaterThan(19);
		expect(stops).toBeLessThan(22);
	});
});

describe('meteredExposure', () => {
	it('gives a frame with no light the exposure of the night sky', () => {
		expect(meteredExposure(frame(1000, 0, 0), 'area', 0.01)).toBe(NIGHT_EXPOSURE);
		expect(meteredExposure(frame(1000, 0, 0), 'flux', 0.01)).toBe(NIGHT_EXPOSURE);
	});

	it('lets a source smaller than the clipped share clip, by area', () => {
		const small = meteredExposure(frame(1000, 0.005, SUNLIT), 'area', 0.01);
		const large = meteredExposure(frame(1000, 0.05, SUNLIT), 'area', 0.01);
		expect(small).toBe(NIGHT_EXPOSURE);
		expect(large * SUNLIT).toBeCloseTo(0.8, 9);
	});

	it('exposes for the mean light, by flux', () => {
		const small = meteredExposure(frame(1000, 0.005, SUNLIT), 'flux', 0.01);
		expect(small * SUNLIT * 0.005).toBeCloseTo(0.18, 9);
	});

	it('keeps the brightest part of a source larger than the clipped share, by area', () => {
		const craft = { luminance: SUNLIT, share: 0.1 };
		const seen = meteredExposure(frame(1000, 0, 0), 'area', 0.01, craft);
		expect(seen * SUNLIT).toBeCloseTo(0.8, 9);
		const speck = meteredExposure(frame(1000, 0, 0), 'area', 0.01, { ...craft, share: 0.001 });
		expect(speck).toBe(NIGHT_EXPOSURE);
	});

	it('adds a source to the mean light by its share, by flux', () => {
		const craft = { luminance: SUNLIT, share: 0.1 };
		const seen = meteredExposure(frame(1000, 0, 0), 'flux', 0.01, craft);
		expect(seen * SUNLIT * 0.1).toBeCloseTo(0.18, 9);
	});

	it('goes no lower than the exposure for the disc of the Sun', () => {
		const least = meteredExposure(frame(1000, 1, 1e15), 'area', 0.01);
		expect(least * SUN_LUMINANCE).toBeCloseTo(0.8, 9);
	});
});
