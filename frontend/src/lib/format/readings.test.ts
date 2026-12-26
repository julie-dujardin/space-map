import { afterEach, describe, expect, it } from 'vitest';
import { getLocale, overwriteGetLocale } from '#lib/paraglide/runtime.js';
import { PC_LY } from '#lib/math/units.ts';
import { EARTH_MASS_KG } from './mass';
import { sigFigures } from './quantities';
import { SOLAR_LUMINOSITY_W } from './light';
import {
	countReading,
	craftMassReading,
	densityReading,
	diameterReading,
	fieldReading,
	gravityReading,
	lengthReading,
	lightYearsReading,
	luminosityReading,
	massReading,
	pressureReading,
	solarMassReading,
	starTemperatureReading,
	type Reading
} from './readings';

/** The text without its bidi isolates and with plain spaces. */
const INVISIBLES = new RegExp('[\\u2060\\u2066-\\u2069]', 'g');
const NO_BREAK = new RegExp('\\u00a0', 'g');
const plain = (value: string | undefined) => value?.replace(INVISIBLES, '').replace(NO_BREAK, ' ');
const plainReading = ({ value, tooltip, definition }: Reading) => ({
	value: plain(value),
	tooltip: plain(tooltip),
	definition
});

describe('a diameter', () => {
	it('reads in kilometres against the body it reaches the floor of', () => {
		expect(plainReading(diameterReading(3_474.8))).toEqual({
			value: '3,475 km',
			tooltip: "27% of Earth's",
			definition: undefined
		});
	});

	it('writes the millions of a star short', () => {
		expect(plainReading(diameterReading(1_391_400, { compact: true }))).toEqual({
			value: '1.39M km',
			tooltip: '9.73× Jupiter',
			definition: undefined
		});
	});

	it('keeps a figure that its source writes', () => {
		expect(diameterReading(12_756, { text: '12,756 ± 2 km' }).value).toBe('12,756 ± 2 km');
	});

	it('never reads a body against itself', () => {
		const jupiter = diameterReading(139_892, { planet: true, self: 'naif-599' });
		expect(plain(jupiter.tooltip)).toBe('11× Earth');
	});
});

describe('the mass of a craft', () => {
	const mass = (value: number, unit = 'tonne') => plain(craftMassReading({ value, unit }).value);

	it('has tonnes in words, in the plural of the figure it shows', () => {
		expect(mass(420)).toBe('420 tonnes');
		expect(mass(1)).toBe('1 tonne');
		expect(mass(0.99999)).toBe('1 tonne');
		expect(mass(1.5)).toBe('1.5 tonnes');
	});

	it('keeps the symbol of the other units', () => {
		expect(mass(260, 'kilogram')).toBe('260 kg');
	});
});

describe('a length in light years', () => {
	it('spells the unit, in the tooltip of a card', () => {
		const written = () => '≥ 170,000';
		expect(plainReading(lightYearsReading(170_000, written))).toEqual({
			value: '≥ 170,000 light-years',
			tooltip: undefined
		});
		expect(plainReading(lightYearsReading(170_000, written, { card: true }))).toEqual({
			value: '≥ 170,000 ly',
			tooltip: '≥ 170,000 light-years'
		});
	});

	it('breaks a line before the words, never inside them', () => {
		const written = () => '4.25';
		const shown = (card: boolean) =>
			lightYearsReading(4.25, written, { card }).value.replace(/[\u2066-\u2069]/g, '');
		expect(shown(false)).toBe('4.25 light-\u2060years');
		expect(shown(true)).toBe('4.25\u00a0ly');
		const scaled = lightYearsReading(2.5e6, () => '2.5').value;
		expect(scaled.replace(/[\u2066-\u2069]/g, '')).toBe('2.5 million light-\u2060years');
	});

	it('spells the unit in the plural of the figure', () => {
		const base = getLocale;
		overwriteGetLocale(() => 'ru');
		try {
			const read = (ly: number) => lightYearsReading(ly, (factor) => sigFigures(ly * factor));
			expect(plain(read(170_000).value)).toBe('170 000 световых лет');
			expect(plain(read(1.5).value)).toBe('1,5 светового года');
			expect(plain(read(2.5e6).value)).toBe('2,5 миллиона световых лет');
		} finally {
			overwriteGetLocale(base);
		}
	});

	it('has no tooltip where the symbol is the word', () => {
		const base = getLocale;
		overwriteGetLocale(() => 'ja');
		try {
			const card = lightYearsReading(170_000, () => '170,000', { card: true });
			expect(card.tooltip).toBeUndefined();
		} finally {
			overwriteGetLocale(base);
		}
	});
});

describe('a mass', () => {
	it('reads in kilograms, whatever unit the export gave it in', () => {
		const jupiter = massReading({ value: 317.828, unit: 'earth_mass' });
		expect(plain(jupiter.value)).toBe('1.90×10²⁷ kg');
		expect(plain(jupiter.tooltip)).toBe('318× Earth');
		expect(plain(massReading({ value: 10.66, unit: 'exagram' }).value)).toBe('1.07×10¹⁶ kg');
	});

	it('keeps the text of a published unit with no factor', () => {
		expect(massReading({ value: 2, unit: 'unknown_unit' }, { text: '≈ 2' })).toEqual({
			value: '≈ 2'
		});
	});

	it('compares a figure that its source writes, with its errors', () => {
		const e = EARTH_MASS_KG;
		const reading = massReading(1.055 * e, {
			text: 'x',
			upperError: 0.055 * e,
			lowerError: 0.055 * e
		});
		expect(plainReading(reading)).toEqual({
			value: 'x',
			tooltip: '(1.06 ± 0.06)× Earth',
			definition: undefined
		});
	});

	it('writes a mass in solar masses as a multiple of the Sun, with its bounds', () => {
		const value = (bounds: Parameters<typeof solarMassReading>[0]) =>
			plain(solarMassReading(bounds).value);
		expect(value({ value: 1.5e12 })).toBe('1.5 trillion times the Sun');
		expect(value({ value: 1.08e12, lower: 0.94e12, upper: 1.28e12 })).toBe(
			'1.08 (0.94–1.28) trillion times the Sun'
		);
		expect(value({ lower: 1e10 })).toBe('≥ 10 billion times the Sun');
		expect(value({ upper: 2e10 })).toBe('< 20 billion times the Sun');
		expect(value({ lower: 1e10, upper: 2e10 })).toBe('10–20 billion times the Sun');
	});

	it('writes a mass below one solar mass as a multiple too', () => {
		expect(plain(solarMassReading({ value: 0.6 }).value)).toBe('0.6× Sun');
		expect(plain(solarMassReading({ value: 1 }).value)).toBe('1× Sun');
		expect(plain(solarMassReading({ lower: 0.5, upper: 1.2 }).value)).toBe('0.5–1.2× Sun');
	});

	it('writes a large mass short on a card, with the words in its tooltip', () => {
		const card = solarMassReading({ value: 4.3e6 }, { card: true });
		expect(plain(card.value)).toBe('4.3M× Sun');
		expect(plain(card.tooltip!)).toBe('4.3 million times the Sun');
		const small = solarMassReading({ value: 21.2 }, { card: true });
		expect([plain(small.value), small.tooltip]).toEqual(['21.2× Sun', undefined]);
	});

	it('compares a value with one bound as the bare value', () => {
		expect(plain(solarMassReading({ value: 5.04e10, lower: 4.52e10 }).value)).toBe(
			'50.4 billion times the Sun'
		);
	});

	it('spells the scale word of the locale', () => {
		const base = getLocale;
		overwriteGetLocale(() => 'de');
		try {
			expect(plain(solarMassReading({ value: 4.3e6 }).value)).toBe('4,3 Millionen Mal die Sonne');
			expect(plain(countReading(1.5e11).tooltip)).toBe('150 Milliarden');
			overwriteGetLocale(() => 'fr');
			expect(plain(solarMassReading({ value: 4.3e6 }).value)).toBe(
				'4,3 millions de fois le Soleil'
			);
			expect(plain(solarMassReading({ value: 2 }).value)).toBe('2× le Soleil');
		} finally {
			overwriteGetLocale(base);
		}
	});
});

describe('a density', () => {
	it('reads against the nearest material', () => {
		expect(plainReading(densityReading(5.51))).toEqual({
			value: '5.51 g/cm³',
			tooltip: '70% of iron',
			definition: undefined
		});
	});

	it('compares a range with the rung between its ends', () => {
		expect(plain(densityReading([140, 160], { text: 't' }).tooltip)).toBe('7.27–8.31× tungsten');
	});
});

describe('a luminosity', () => {
	it('reads in watts against the Sun', () => {
		expect(plainReading(luminosityReading(25.4 * SOLAR_LUMINOSITY_W))).toEqual({
			value: '9.72×10²⁷ W',
			tooltip: '25.4× Sun',
			definition: undefined
		});
		expect(luminosityReading(SOLAR_LUMINOSITY_W).tooltip).toBeUndefined();
	});
});

describe('the temperature of a star', () => {
	it.each([
		['Proxima Centauri', 3_042, "53% of the Sun's temperature"],
		['Sirius A', 9_940, "1.72× the Sun's temperature"],
		['the Sun', 5_772, undefined]
	])('compares %s with the Sun in kelvin', (_, k, expected) => {
		expect(plain(starTemperatureReading(k).tooltip)).toBe(expected);
	});
});

describe('a gravity', () => {
	it('reads in gees, with m/s² in the tooltip and the level as definition', () => {
		expect(plainReading(gravityReading(3.72, undefined))).toEqual({
			value: '0.38 g',
			tooltip: '3.7 m/s²',
			definition: 'Gravity at the surface'
		});
	});

	it('gives a card one tooltip, the level first', () => {
		expect(plainReading(gravityReading(274, 'photosphere', { card: true }))).toEqual({
			value: '28 g',
			tooltip: 'Gravity at the photosphere — 270 m/s²',
			definition: undefined
		});
	});

	it('keeps a published unit with no factor, and its level', () => {
		const reading = gravityReading({ value: 2, unit: 'kilometre' }, undefined);
		expect(reading.tooltip).toBeUndefined();
		expect(reading.definition).toBe('Gravity at the surface');
	});
});

describe('a pressure', () => {
	it('reads against Earth at sea level, with the level as definition', () => {
		expect(plainReading(pressureReading({ pa: 636, level: 'areoid' }))).toEqual({
			value: '≈ 636 Pa',
			tooltip: "0.63% of Earth's",
			definition: "Air pressure at the areoid, Mars's zero-elevation surface"
		});
	});

	it('gives a card one tooltip, and an upper limit its sign', () => {
		const reading = pressureReading(
			{ pa: 1e-9, level: 'surface', qualifier: 'upper_limit' },
			{ card: true }
		);
		expect(plain(reading.value)).toBe('< 1×10⁻⁹ Pa');
		expect(plain(reading.tooltip)).toMatch(/^Air pressure at the surface — /);
	});
});

describe('a magnetic field', () => {
	const jupiter = { value: 4.17e-4, range: [3.2e-4, 2e-3] as [number, number] };

	it('reads with its width in a row, against Earth', () => {
		expect(plainReading(fieldReading(jupiter))).toEqual({
			value: '417 µT (320–2,000 µT)',
			tooltip: '14× Earth',
			definition: 'Surface magnetic field strength'
		});
	});

	it('leaves the width to the tooltip on a card', () => {
		expect(plainReading(fieldReading(jupiter, { card: true }))).toEqual({
			value: '417 µT',
			tooltip: 'Surface magnetic field strength — 417 µT (320–2,000 µT) — 14× Earth',
			definition: undefined
		});
	});
});

describe('a count', () => {
	it('is compact from a million, with its scale word in the tooltip', () => {
		expect(countReading(1_196)).toEqual({ value: '1,196' });
		expect(plainReading(countReading(25_000_000))).toEqual({
			value: '25M',
			tooltip: '25 million',
			definition: undefined
		});
	});

	it('gives the exact count where the compact form rounds it', () => {
		expect(plain(countReading(180_622_691).tooltip)).toBe('181 million — 180,622,691');
	});

	it('gives only the exact count where the value already spells the word', () => {
		const base = getLocale;
		overwriteGetLocale(() => 'ja');
		try {
			expect(plainReading(countReading(180_622_691))).toEqual({
				value: '1.81億',
				tooltip: '180,622,691',
				definition: undefined
			});
			expect(countReading(1.5e8)).toEqual({ value: '1.5億', tooltip: undefined });
		} finally {
			overwriteGetLocale(base);
		}
	});
});

describe('a length in a language that counts in 10⁴ and 10⁸', () => {
	const base = getLocale;
	afterEach(() => overwriteGetLocale(base));

	it.each([
		['ja', '万光年', '億光年'],
		['zh', '万光年', '亿光年']
	] as const)('has its words, on a card too: %s', (locale, man, oku) => {
		overwriteGetLocale(() => locale);
		const pc = (ly: number) => ly / PC_LY;
		expect(plainReading(lengthReading(pc(2.54e6), { error: pc(0.11e6) })).value).toBe(
			`254 ± 11${man}`
		);
		expect(plainReading(lengthReading(pc(1.32e9), { card: true }))).toEqual({
			value: `13.2${oku}`,
			tooltip: undefined,
			definition: undefined
		});
	});
});
