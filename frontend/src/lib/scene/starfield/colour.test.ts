import { describe, expect, it } from 'vitest';
import {
	bpRpFromTeff,
	galaxyColours,
	galaxyTeff,
	photosphereColour,
	planckianRgb,
	starColours,
	teffFromBpRp
} from './colour';

describe('star colour', () => {
	it('prefers photospheric temperature, then photometry, then neutral white', () => {
		expect(photosphereColour(3000, -0.12)).toEqual(planckianRgb(3000, [0, 0, 0]));
		for (const temperature of [null, NaN, Infinity, 0, -10]) {
			expect(photosphereColour(temperature, 0.823)).toEqual(planckianRgb(5770, [0, 0, 0]));
		}
		expect(photosphereColour(null, null)).toEqual([1, 1, 1]);
		expect(photosphereColour(null, NaN)).toEqual([1, 1, 1]);
	});

	it('reads the dwarf sequence and clamps at its ends', () => {
		expect(teffFromBpRp(0.823)).toBe(5770);
		expect(teffFromBpRp(0.8275)).toBeCloseTo(5745, 6);
		expect(teffFromBpRp(-1)).toBe(10700);
		expect(teffFromBpRp(9)).toBe(2420);
	});

	it('falls in temperature as the colour reddens', () => {
		let last = Infinity;
		for (let c = -0.2; c < 5.2; c += 0.05) {
			const t = teffFromBpRp(c);
			expect(t).toBeLessThanOrEqual(last);
			last = t;
		}
	});

	it('gives a hot star blue, a cool one red, and the Sun near white', () => {
		const rgb: [number, number, number] = [0, 0, 0];
		planckianRgb(10000, rgb);
		expect(rgb[2]).toBe(1);
		expect(rgb[0]).toBeLessThan(0.9);
		planckianRgb(3000, rgb);
		expect(rgb[0]).toBe(1);
		expect(rgb[2]).toBeLessThan(0.4);
		planckianRgb(5770, rgb);
		expect(rgb[0]).toBe(1);
		expect(rgb[2]).toBeGreaterThan(0.75);
	});

	it('writes three bytes per star, white for no colour', () => {
		const out = starColours(new Float32Array([NaN, 0.823, 3.8]), new Uint8Array(9));
		expect([...out.subarray(0, 3)]).toEqual([255, 255, 255]);
		expect(out[3]).toBe(255);
		expect(out[8]).toBeLessThan(out[6]);
	});
});

describe('BP−RP from Teff', () => {
	it('inverts the dwarf rows, linear between them, the nearest end outside', () => {
		for (const c of [-0.12, 0.005, 0.5, 0.823, 1.53, 2.94, 4.5, 5.1]) {
			expect(bpRpFromTeff(teffFromBpRp(c))).toBeCloseTo(c, 9);
		}
		// Between 5770 K (0.823) and 5720 K (0.832).
		expect(bpRpFromTeff(5745)).toBeCloseTo(0.8275, 9);
		expect(bpRpFromTeff(40000)).toBe(-0.12);
		expect(bpRpFromTeff(1000)).toBe(5.1);
	});
});

describe('galaxy colours', () => {
	it('draws early types red, spirals white to yellow and irregulars blue', () => {
		const out = galaxyColours(new Float32Array([0.77, 0.52, 0.2]), new Uint8Array(9));
		const [early, spiral, irregular] = [0, 3, 6].map((i) => [...out.subarray(i, i + 3)]);
		expect(early[0]).toBe(255);
		expect(early[2]).toBeLessThan(early[1]);
		expect(early[1]).toBeLessThan(200);
		expect(spiral[0]).toBe(255);
		expect(spiral[2]).toBeGreaterThan(200);
		expect(irregular[2]).toBe(255);
		expect(irregular[0]).toBeLessThan(irregular[2]);
	});

	it('is white for no colour and holds the nearest end outside the palette', () => {
		const out = galaxyColours(new Float32Array([NaN, 5, 1.2, -3, -0.1]), new Uint8Array(15));
		expect([...out.subarray(0, 3)]).toEqual([255, 255, 255]);
		expect([...out.subarray(3, 6)]).toEqual([...out.subarray(6, 9)]);
		expect([...out.subarray(9, 12)]).toEqual([...out.subarray(12, 15)]);
	});

	it('interpolates the palette temperature between its rows', () => {
		expect(galaxyTeff(0.2)).toBe(11000);
		expect(galaxyTeff(0.34)).toBeCloseTo(8750, 6);
		expect(galaxyTeff(9)).toBe(3000);
	});
});
