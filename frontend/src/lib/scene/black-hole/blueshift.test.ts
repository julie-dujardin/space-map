import { describe, expect, it } from 'vitest';
import { planckianRgb } from '#lib/scene/starfield/colour.ts';
import { BH_SHIFT_GLSL, blueshift, blueshiftFactor, colourMired } from './blueshift.ts';

const colour = (teff: number) => planckianRgb(teff, [0, 0, 0]);

describe('the blueshift of a static observer', () => {
	it('is 1 / √(1 − 1/r)', () => {
		expect(blueshiftFactor(1.01)).toBeCloseTo(10.0499, 4);
		expect(blueshiftFactor(100) - 1).toBeCloseTo(0.005038, 6);
	});

	it('reads a temperature back from its colour to 1%', () => {
		for (let teff = 2400; teff <= 25000; teff *= 1.03) {
			expect(Math.abs(1e6 / colourMired(colour(teff)) / teff - 1)).toBeLessThan(0.01);
		}
	});

	it('changes nothing at g = 1, whatever the colour', () => {
		for (const rgb of [colour(3000), colour(9000), [1, 1, 1], [1, 0.3, 0.6]]) {
			const seen = blueshift(rgb, 1);
			expect(seen.gain).toBe(1);
			seen.rgb.forEach((c, k) => expect(c).toBeCloseTo(rgb[k], 12));
		}
	});

	it('gives the colour of the black body at g·T', () => {
		const seen = blueshift(colour(4000), 2).rgb;
		colour(8000).forEach((c, k) => expect(seen[k]).toBeCloseTo(c, 2));
	});

	it('scales the band flux by the ratio of the Planck functions', () => {
		// A hot star is on the Rayleigh–Jeans side, where the ratio goes to g.
		expect(blueshift(colour(25000), 1.5).gain).toBeGreaterThan(1.5);
		expect(blueshift(colour(25000), 1.5).gain).toBeLessThan(1.9);
		// A cool star gains far more, and every star gains less than g⁴ of a hot one.
		expect(blueshift(colour(3000), 1.5).gain).toBeGreaterThan(1.5 ** 4);
		const x = 14387.77 / 0.6218 / 5772;
		expect(blueshift(colour(5772), 1.2).gain).toBeCloseTo(Math.expm1(x) / Math.expm1(x / 1.2), 1);
	});

	it('writes its table into the shader', () => {
		expect(BH_SHIFT_GLSL).toMatch(/const float BH_MIRED\[49\] = float\[\]\(/);
	});
});
