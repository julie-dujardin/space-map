import { afterEach, describe, expect, it } from 'vitest';
import { getLocale, overwriteGetLocale } from '#lib/paraglide/runtime.js';
import { formatEarthCoordinates } from './coordinates';

const locale = getLocale;
afterEach(() => overwriteGetLocale(locale));

const plain = (lat: number, lon: number) =>
	formatEarthCoordinates(lat, lon).replace(/[\u2066-\u2069]/g, '');

describe('formatEarthCoordinates', () => {
	it('gives west below 180°, from either range of longitude', () => {
		expect(plain(28.60839, 279.39585)).toBe('28.6084° N, 80.6042° W');
		expect(plain(28.60839, -80.60415)).toBe('28.6084° N, 80.6042° W');
	});

	it('writes the hemisphere as the language does', () => {
		overwriteGetLocale(() => 'fr');
		expect(plain(28.60839, 279.39585)).toBe('28,6084° N, 80,6042° O');
	});

	it('names each hemisphere', () => {
		expect(plain(-39.26, 177.8649)).toBe('39.2600° S, 177.8649° E');
	});
});
