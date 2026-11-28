import { describe, expect, it } from 'vitest';
import { EARTH_ID } from '#lib/constants.ts';
import {
	EARTH_MASS_KG,
	formatMass,
	JUPITER_MASS_KG,
	massComparison,
	MOON_MASS_KG,
	sizeComparison,
	SOLAR_MASS_KG
} from './mass';

/** The text without its bidi isolates and with plain spaces. */
const INVISIBLES = new RegExp('[\\u2060\\u2066-\\u2069]', 'g');
const NO_BREAK = new RegExp('\\u00a0', 'g');
const plain = (value: string | undefined) => value?.replace(INVISIBLES, '').replace(NO_BREAK, ' ');

describe('a mass', () => {
	it('reads in kilograms on its power of ten', () => {
		expect(plain(formatMass(EARTH_MASS_KG))).toBe('5.97×10²⁴ kg');
	});

	it.each([
		['the Sun', SOLAR_MASS_KG, '1,050× Jupiter'],
		['Jupiter', JUPITER_MASS_KG, '318× Earth'],
		['Saturn', 5.683e26, "30% of Jupiter's"],
		['Proxima Centauri', 0.1221 * SOLAR_MASS_KG, "12% of the Sun's"],
		['the Moon', MOON_MASS_KG, "1.2% of Earth's"],
		['Earth', EARTH_MASS_KG, undefined],
		['Pluto', 1.303e22, "18% of the Moon's"],
		['Ceres', 9.39e20, "1.3% of the Moon's"],
		["Saturn's rings", 1.54e19, "0.021% of the Moon's"],
		['Phobos', 1.07e16, undefined]
	])('compares %s with the largest body it reaches the floor of', (_, kg, expected) => {
		expect(plain(massComparison(kg))).toBe(expected);
	});

	it('carries its errors into the comparison', () => {
		const e = EARTH_MASS_KG;
		expect(plain(massComparison(1.055 * e, 0.055 * e, 0.055 * e))).toBe('(1.06 ± 0.06)× Earth');
		// At the digits of the rounded figure: "10", not "10.00".
		expect(plain(massComparison(9.996 * e, 0.7 * e, 0.7 * e))).toBe('(10.0 ± 0.7)× Earth');
		expect(plain(massComparison(9.996 * e, 0.02 * e, 0.02 * e))).toBe('10× Earth');
		expect(plain(massComparison(1.37 * e, 0.07 * e, 0.2 * e))).toBe('1.37 (1.17–1.44)× Earth');
	});

	it('never reads a body against itself', () => {
		const jupiter = 0.99 * JUPITER_MASS_KG;
		expect(plain(massComparison(jupiter))).toBe("99% of Jupiter's");
		expect(plain(massComparison(jupiter, null, null, { self: 'naif-599' }))).toBe('315× Earth');
		expect(massComparison(0.98 * EARTH_MASS_KG, null, null, { self: EARTH_ID })).toBeUndefined();
	});
});

describe('sizeComparison', () => {
	it('reads a star against the Sun', () => {
		expect(sizeComparison(725 * 695_700)).toContain('725');
		expect(sizeComparison(725 * 695_700)).toContain('the Sun');
	});

	it('takes the next reference down at parity', () => {
		expect(sizeComparison(695_700)).toContain('Jupiter');
	});

	it('gives a small star as a share of the Sun', () => {
		expect(sizeComparison(0.14 * 695_700)).toContain('14%');
	});

	it('reads a white dwarf against Earth', () => {
		expect(sizeComparison(9_000)).toContain('Earth');
	});

	it('reads the Moon against Earth, and a smaller body against the Moon', () => {
		expect(plain(sizeComparison(1_737.4))).toBe("27% of Earth's");
		expect(plain(sizeComparison(470))).toBe("27% of the Moon's");
		expect(sizeComparison(10)).toBeUndefined();
	});

	it('gives Earth no comparison', () => {
		expect(sizeComparison(6_371)).toBeUndefined();
	});

	it('never reads a planet against the Sun', () => {
		expect(plain(sizeComparison(1.38 * 71_492, { planet: true }))).toBe('1.38× Jupiter');
		expect(plain(sizeComparison(71_492, { planet: true }))).toBe('11.2× Earth');
		expect(plain(sizeComparison(1_737.4, { planet: true }))).toBe("27% of Earth's");
	});

	it("reads Jupiter's mean and polar radii against Earth, not Jupiter", () => {
		const jupiter = { planet: true, self: 'naif-599' };
		expect(plain(sizeComparison(69_946, { planet: true }))).toBe("98% of Jupiter's");
		expect(plain(sizeComparison(69_946, jupiter))).toBe('11× Earth');
		expect(plain(sizeComparison(66_854, jupiter))).toBe('10.5× Earth');
	});

	it("gives Earth's own radii no comparison, not even the Moon's", () => {
		for (const km of [6_378.137, 6_356.752, 6_371])
			expect(sizeComparison(km, { planet: true, self: EARTH_ID })).toBeUndefined();
	});

	it('reads the Moon against Earth when the Moon is the subject', () => {
		expect(plain(sizeComparison(1_737.4, { self: 'naif-301' }))).toBe("27% of Earth's");
	});
});
