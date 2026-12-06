import { describe, expect, it } from 'vitest';
import {
	formatDeclination,
	formatRightAscension,
	plusMinus,
	starClassLabel,
	withBounds,
	withError
} from './star';
import { ltrIsolate, quantityIsolate } from './bidi';
import { errorDecimals, fixed } from './quantities';

/** The text without its isolates and word joiners, with plain spaces. */
const INVISIBLES = new RegExp('[\\u2060\\u2066-\\u2069]', 'g');
const NBSP = String.fromCharCode(0xa0);
const NO_BREAK = new RegExp(NBSP, 'g');
const plain = (s: string) => s.replace(INVISIBLES, '').replace(NO_BREAK, ' ');

describe('star value formatting', () => {
	it('keeps two significant figures of the error', () => {
		expect(errorDecimals(1.58)).toBe(1);
		expect(errorDecimals(0.0499)).toBe(3);
		expect(errorDecimals(25.9)).toBe(0);
		expect(errorDecimals(Math.fround(0.01))).toBe(3);
		expect(errorDecimals(0)).toBe(2);
	});

	it('writes a value and its error at that precision', () => {
		expect(plain(plusMinus(379.20999, 1.58, 'mas'))).toBe('379.2 ± 1.6 mas');
		expect(plain(plusMinus(768.0665, 0.04987, 'mas'))).toBe('768.067 ± 0.050 mas');
		expect(plain(plusMinus(3.805, null, '', 3))).toBe('3.805');
		expect(plain(plusMinus(-3781.741, 0.031))).toBe('-3,781.741 ± 0.031');
	});

	it('isolates the figures of a value as LTR, with or without an error, and leaves a bare figure plain', () => {
		expect(plusMinus(379.20999, 1.58, 'mas')).toBe(
			quantityIsolate(`${ltrIsolate(`379.2 ±${NBSP}1.6`)}${NBSP}mas`)
		);
		expect(plusMinus(0.489, null, 'mas', 3)).toBe(
			quantityIsolate(`${ltrIsolate('0.489')}${NBSP}mas`)
		);
		expect(plusMinus(1.141, 0, 'µm⁻¹', 3)).toBe(
			quantityIsolate(`${ltrIsolate('1.141')}${NBSP}µm⁻¹`)
		);
		expect(plusMinus(3.805, null, '', 3)).toBe('3.805');
		expect(withBounds(1.3, null, null, 'pc')).toBe(
			quantityIsolate(`${ltrIsolate('1.30')}${NBSP}pc`)
		);
		expect(withBounds(301, 258, 360, 'pc')).toBe(
			quantityIsolate(`${ltrIsolate('301')}${NBSP}pc (${ltrIsolate('258–\u2060360')}${NBSP}pc)`)
		);
	});

	it('keeps each span in the order of its figures, with the unit in its own direction', () => {
		expect(plain(withBounds(13.28, 11.93, 13.5, 'מיליארד שנה'))).toBe(
			'13.28 מיליארד שנה (11.93–13.50 מיליארד שנה)'
		);
		expect(withBounds(13.28, 11.93, 13.5, 'מיליארד שנה')).toContain(
			`(${ltrIsolate('11.93–\u206013.50')}${NBSP}מיליארד${NBSP}שנה)`
		);
		expect(withBounds(1.95e30, 1.8e30, 2.2e30, 'kg', true, 30)).toContain(
			`(${ltrIsolate('1.80–\u20602.20×10³⁰')}${NBSP}kg)`
		);
	});

	it('puts an error in another unit after a coordinate', () => {
		expect(withError('06ʰ 45ᵐ 09.25ˢ', 1.234, 'mas')).toBe(
			ltrIsolate(`06ʰ 45ᵐ 09.25ˢ ±${NBSP}1.2 mas`)
		);
		expect(withError('06ʰ 45ᵐ 09.25ˢ', null, 'mas')).toBe('06ʰ 45ᵐ 09.25ˢ');
	});

	it('uses the shared spacing around units', () => {
		const text = plusMinus(1.30197, 0.000085, 'pc');
		expect(text).toContain(`±${NBSP}`);
		expect(plain(text)).toContain(' pc');
	});

	it('writes near-symmetric bounds as an error, the others as a span', () => {
		expect(plain(withBounds(2.637, 2.626, 2.648, 'pc'))).toBe('2.637 ± 0.011 pc');
		expect(plain(withBounds(301, 258, 360, 'pc'))).toBe('301 pc (258–360 pc)');
		expect(plain(withBounds(-0.1806, -0.1816, -0.1786, 'dex'))).toBe(
			'-0.1806 dex (-0.1816 – -0.1786 dex)'
		);
		expect(plain(withBounds(5.1, null, 5.2))).toBe('5.10');
	});

	it('writes a value on a bound or past it as the span, not as a mirrored error', () => {
		expect(plain(withBounds(10, 8, 10, 'Gyr'))).toBe('10.0 Gyr (8.0–10.0 Gyr)');
		expect(plain(withBounds(0, 0, 0.12))).toBe('0.000 (0.000–0.120)');
		expect(plain(withBounds(7.9, 8, 10, 'Gyr'))).toBe('7.9 Gyr (8.0–10.0 Gyr)');
	});

	it('rounds a large error to two figures only where asked', () => {
		expect(plain(withBounds(731_000, 709_000, 752_000, 'km'))).toBe('731,000 ± 21,500 km');
		expect(plain(withBounds(731_234, 709_123, 752_345, 'km', true))).toBe('731,000 ± 22,000 km');
		expect(plain(withBounds(730_485, 600_000, 730_485, 'km', true))).toBe(
			'730,000 km (600,000–730,000 km)'
		);
	});

	it('writes right ascension in time and declination in arc, to their errors', () => {
		expect(plain(formatRightAscension(101.28715533, -16.71611586, 1.2))).toBe('06ʰ 45ᵐ 08.917279ˢ');
		expect(plain(formatDeclination(-16.71611586, 1.0))).toBe('-16° 42′ 58.0171″');
		expect(plain(formatDeclination(-0.25, 1000))).toBe('-00° 15′ 00.0″');
		expect(plain(formatDeclination(45, null))).toBe('+45° 00′ 00.0″');
	});

	it('carries a rounded 60 up to the next field', () => {
		expect(plain(formatRightAscension(15 * (1 + 59 / 60 + 59.9999 / 3600), 0, 15_000))).toBe(
			'02ʰ 00ᵐ 00.0ˢ'
		);
		expect(plain(formatDeclination(10 + 59 / 60 + 59.99 / 3600, 1000))).toBe('+11° 00′ 00.0″');
	});

	it('formats in the reader’s locale', () => {
		expect(fixed(1234.5, 1)).toBe('1,234.5');
	});
});

describe('starClassLabel', () => {
	it('labels every compact class of the export', () => {
		const classes = ['white dwarf', 'pulsar', 'binary pulsar', 'magnetar', 'black hole'];
		const labels = [...classes, 'neutron star', 'X-ray binary'].map(starClassLabel);
		expect(labels.slice(-2)).toEqual(['Neutron star', 'X-ray binary']);
		for (const [i, cls] of classes.entries()) expect(labels[i]).not.toBe(cls);
	});
});
