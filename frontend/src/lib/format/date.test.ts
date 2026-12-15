import { describe, it, expect, vi } from 'vitest';

vi.mock('#lib/paraglide/runtime.js', () => ({ getLocale: () => 'en-US' }));

import { formatIsoDate, formatIsoDateShort, formatIsoRelative, formatJulianDate } from './date';

describe('formatIsoDate', () => {
	it.each([
		{ name: 'leading + at midnight', raw: '+1801-01-01T00:00:00Z', expected: 'January 1, 1801' },
		{
			name: 'non-midnight with time',
			raw: '+2024-06-15T14:30:00Z',
			expected: 'June 15, 2024 2:30:00 PM'
		},
		{ name: 'unsigned ISO datetime', raw: '2024-01-01T00:00:00Z', expected: 'January 1, 2024' },
		{ name: 'plain date without time', raw: '2024-01-01', expected: 'January 1, 2024' },
		// Wikidata reduced precision: month=00 / day=00 mean the lower components are unknown.
		{ name: 'year-only modern', raw: '+2024-00-00T00:00:00Z', expected: '2024' },
		{ name: 'month-only modern', raw: '+1980-06-00T00:00:00Z', expected: 'June 1980' },
		// BCE: ISO year 0 = 1 BCE, so -0466 renders as 467 BC, -0099 as 100 BC.
		{
			name: 'BCE year-only (Halley first sighting)',
			raw: '-0466-00-00T00:00:00Z',
			expected: '467 BC'
		},
		{ name: 'BCE full precision', raw: '-0099-03-15T00:00:00Z', expected: 'March 15, 100 BC' },
		// Early-AD year-only (e.g. early Halley apparition)
		{ name: 'early-AD year-only', raw: '+0240-00-00T00:00:00Z', expected: '240' },
		// Truncated forms (Commons-image dates from the data exporter)
		{ name: 'truncated year', raw: '2009', expected: '2009' },
		{ name: 'truncated year-month', raw: '2009-10', expected: 'October 2009' },
		{ name: 'signed truncated year', raw: '+2009', expected: '2009' },
		// SBDB stores ancient observation dates with 3-digit unpadded years
		// (e.g. C/568 O1 → "568-11-05"); parser must accept <4-digit years.
		{ name: '3-digit-year SBDB date', raw: '568-11-05', expected: 'November 5, 568' },
		{ name: '3-digit-year BCE SBDB date', raw: '-43-05-30', expected: 'May 30, 44 BC' },
		// Probe events are written to the precision the sources have; a record
		// with no seconds must not be rendered as though it had them.
		{
			name: 'minute-precision event date',
			raw: '2023-09-24T14:52Z',
			expected: 'September 24, 2023 2:52 PM'
		},
		{
			name: 'second-precision event date',
			raw: '1969-07-20T20:17:40Z',
			expected: 'July 20, 1969 8:17:40 PM'
		},
		// Download records are written by Python's `isoformat`: microseconds and
		// a numeric offset rather than a bare Z.
		{
			name: 'fractional seconds with +00:00 offset',
			raw: '2026-09-11T20:09:06.422377+00:00',
			expected: 'September 11, 2026 8:09:06 PM'
		},
		{
			name: 'non-UTC offset resolves to the same instant',
			raw: '2026-09-11T22:09:06+02:00',
			expected: 'September 11, 2026 8:09:06 PM'
		}
	])('$name → $expected', ({ raw, expected }) => {
		expect(formatIsoDate(raw)).toBe(expected);
	});

	it('returns raw string when unparseable', () => {
		expect(formatIsoDate('not a date')).toBe('not a date');
	});
});

describe('formatJulianDate', () => {
	it('formats J2000 as a readable date', () => {
		const result = formatJulianDate(2451545.0);
		expect(result).toContain('2000');
	});

	// BCE Julian dates (e.g. orbit epoch for C/-43 K1) must include the era
	// marker — otherwise "44 BC" renders as a bare "44" indistinguishable from AD.
	it('formats a BCE Julian date with era', () => {
		// JD 1705532.5 = -0043-06-26 (proleptic Gregorian) = 44 BC.
		const result = formatJulianDate(1705532.5);
		expect(result).toContain('44');
		expect(result).toContain('BC');
	});

	it("gives the date at UTC, whatever the reader's zone", async () => {
		// M101 ULX-1's first detection, MJD 51629.0278: 2000-03-26 00:40 UTC, the
		// evening before in New York. Fresh modules, as formats cache their zone.
		vi.stubEnv('TZ', 'America/New_York');
		vi.resetModules();
		try {
			const date = await import('./date');
			expect(date.formatJulianDate(51629.0278 + 2_400_000.5)).toBe('Mar 26, 2000');
		} finally {
			vi.unstubAllEnvs();
		}
	});

	it('gives the UTC time to the minute when asked', () => {
		const value = formatJulianDate(2453639.119, true);
		expect(value.replace(/\s/g, ' ')).toBe('Sep 25, 2005 2:51 PM UTC');
		expect(value.split(' ')).toHaveLength(2);
	});
});

describe('formatIsoDateShort', () => {
	it('abbreviates the month so a table column can carry it', () => {
		expect(formatIsoDateShort('2026-09-11T20:09:06.422377+00:00')).toBe('Sep 11, 2026');
	});

	it('returns raw string when unparseable', () => {
		expect(formatIsoDateShort('not a date')).toBe('not a date');
	});
});

describe('formatIsoRelative', () => {
	const now = Date.parse('2026-09-19T13:15:00Z');

	it.each([
		{ raw: '2026-09-12T13:15:00Z', expected: '7 days ago' },
		{ raw: '2026-06-19T13:15:00Z', expected: '3 months ago' },
		// Numeric even at one unit: "last month" would not compare against "3 months ago".
		{ raw: '2026-08-19T13:15:00Z', expected: '1 month ago' },
		{ raw: '2026-09-11T20:09:06.422377+00:00', expected: '8 days ago' }
	])('$raw → $expected', ({ raw, expected }) => {
		expect(formatIsoRelative(raw, now)).toBe(expected);
	});
});
