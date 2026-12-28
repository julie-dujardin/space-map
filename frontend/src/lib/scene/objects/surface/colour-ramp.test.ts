import { describe, expect, it } from 'vitest';
import { bakeRamp, datumTerms, RAMP_SIZE, rampColour, rampPlace } from './colour-ramp';

const scale = {
	stops: [
		[-8, '#000000'],
		[0, '#204060'],
		[12, '#ffffff']
	]
} as const;

describe('rampColour', () => {
	it('gives a stop its colour, and goes linearly between two', () => {
		expect(rampColour(scale, 0)).toEqual([0x20, 0x40, 0x60]);
		expect(rampColour(scale, -4)).toEqual([0x10, 0x20, 0x30]);
	});

	it('stays flat past the ends', () => {
		expect(rampColour(scale, -20)).toEqual([0, 0, 0]);
		expect(rampColour(scale, 40)).toEqual([255, 255, 255]);
	});
});

it('bakes the ends of the scale into the end texels', () => {
	const ramp = bakeRamp(scale);
	expect([...ramp.slice(0, 4)]).toEqual([0, 0, 0, 255]);
	expect([...ramp.slice((RAMP_SIZE - 1) * 4)]).toEqual([255, 255, 255, 255]);
});

describe('rampPlace', () => {
	it('is linear in the value', () => {
		expect(rampPlace(scale, 2)).toBeCloseTo(0.5);
	});

	it('is linear in the logarithm of the value on a log scale', () => {
		const log = {
			log: true,
			stops: [
				[1, '#000000'],
				[100, '#ffffff']
			]
		} as const;
		expect(rampPlace(log, 1)).toBe(0);
		expect(rampPlace(log, 10)).toBeCloseTo(0.5);
	});
});

it('gives the radius of a datum at the equator and the pole, and none without one', () => {
	const [radius, bulge] = datumTerms({ equatorial_radius_km: 482, polar_radius_km: 446 });
	expect(radius).toBe(482);
	expect(radius / Math.sqrt(1 + bulge)).toBeCloseTo(446, 9);
	expect(datumTerms(undefined)).toEqual([0, 0]);
});
