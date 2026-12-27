import { getLocale } from '#lib/paraglide/runtime.js';
import { getSettings } from '#lib/state/settings.svelte.ts';
import { jdToDate } from '#lib/time/jd.ts';
import {
	calendarDateFormat,
	formatDecimalTime,
	type CalendarDateFormat
} from '#lib/time/calendars/index.ts';

function pad(n: number, width = 2): string {
	const s = String(Math.abs(n));
	return s.length >= width ? s : '0'.repeat(width - s.length) + s;
}

/**
 * Format a UTC Date as ISO 8601, omitting reduced-precision components
 * (month=0 / day=0). Honors `opts` to decide whether to emit the time portion.
 */
function formatIso8601(
	date: Date,
	{
		month,
		day,
		hasTime,
		hasSeconds = true
	}: { month: number; day: number; hasTime: boolean; hasSeconds?: boolean }
): string {
	const year = date.getUTCFullYear();
	const sign = year < 0 ? '-' : year > 9999 ? '+' : '';
	const yStr = pad(Math.abs(year), 4);
	let out = `${sign}${yStr}`;
	if (month > 0) out += `-${pad(date.getUTCMonth() + 1)}`;
	if (day > 0) out += `-${pad(date.getUTCDate())}`;
	if (hasTime) {
		out += `T${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}`;
		// A source that wrote no seconds did not claim any.
		if (hasSeconds) out += `:${pad(date.getUTCSeconds())}`;
		out += 'Z';
	}
	return out;
}

function formatLocaleDate(d: Date, month: 'long' | 'short' = 'long', timeZone?: string): string {
	const opts: Intl.DateTimeFormatOptions = { year: 'numeric', month, day: 'numeric', timeZone };
	// JS Date has no year 0; getUTCFullYear() < 1 means BCE (proleptic Gregorian).
	if (d.getUTCFullYear() < 1) opts.era = 'short';
	return cachedDateTimeFormat(opts).format(d);
}

interface ParsedIsoDate {
	date: Date;
	month: number;
	day: number;
	isBCE: boolean;
	hasTime: boolean;
	/** Whether the string carried a seconds field at all. */
	hasSeconds: boolean;
}

/**
 * Parse an ISO 8601 date string into its components. Handles plain dates
 * ("2024-01-15"), ISO datetimes ("2024-01-15T00:00:00Z"), Wikidata-style
 * signed strings ("+1801-01-01T00:00:00Z", "-0466-00-00T00:00:00Z"), and
 * truncated forms ("2024", "2024-06") where omitted components signal
 * unknown precision — equivalent to the Wikidata "00" placeholder. The
 * seconds field is optional ("2023-09-24T14:52Z"), and a time may carry
 * fractional seconds and a numeric offset, the form Python's `isoformat`
 * writes ("2026-09-11T20:09:06.422377+00:00"). A time without a zone is
 * read as UTC, as the rest of the pipeline writes it.
 */
export function parseIsoDate(raw: string): ParsedIsoDate | null {
	const m = raw.match(
		/^([+-]?)(\d+)(?:-(\d{2})(?:-(\d{2}))?)?(?:T(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?(Z|[+-]\d{2}:?\d{2})?)?$/
	);
	if (!m) return null;
	const [, sign, yearStr, monthStr = '00', dayStr = '00', hh, mm, ss, frac, zone] = m;
	const isBCE = sign === '-';
	const yearAbs = parseInt(yearStr, 10);
	const month = parseInt(monthStr, 10);
	const day = parseInt(dayStr, 10);

	const date = new Date(0);
	date.setUTCFullYear(isBCE ? -yearAbs : yearAbs, (month || 1) - 1, day || 1);
	if (hh !== undefined) {
		date.setUTCHours(
			parseInt(hh, 10),
			parseInt(mm, 10),
			ss === undefined ? 0 : parseInt(ss, 10),
			frac === undefined ? 0 : Math.round(Number(`0.${frac}`) * 1000)
		);
		if (zone !== undefined && zone !== 'Z') {
			const [, offSign, offHH, offMM] = zone.match(/^([+-])(\d{2}):?(\d{2})$/)!;
			const minutes = (parseInt(offHH, 10) * 60 + parseInt(offMM, 10)) * (offSign === '-' ? -1 : 1);
			date.setTime(date.getTime() - minutes * 60_000);
		}
	}
	if (isNaN(date.getTime())) return null;

	const hasTime = hh !== undefined && (hh !== '00' || mm !== '00' || (ss ?? '00') !== '00');
	return { date, month, day, isBCE, hasTime, hasSeconds: ss !== undefined };
}

// Only a handful of option shapes exist, but the event lists call this per
// row; constructing an Intl.DateTimeFormat each time is the expensive part.
// Formats in the reader's locale and calendar.
const dateTimeFormats = new Map<string, CalendarDateFormat>();
function cachedDateTimeFormat(opts: Intl.DateTimeFormatOptions): CalendarDateFormat {
	const locale = getLocale();
	const calendar = getSettings().resolvedCalendar;
	const key = `${locale}|${calendar}|${JSON.stringify(opts)}`;
	let format = dateTimeFormats.get(key);
	if (!format) {
		dateTimeFormats.set(key, (format = calendarDateFormat(locale, calendar, opts)));
	}
	return format;
}

/** Formatter per (options object, locale, calendar, hour12): the time bar
 *  formats on a fixed options object many times per second, so identity beats
 *  a JSON key. */
const formatsByOpts = new WeakMap<Intl.DateTimeFormatOptions, Map<string, CalendarDateFormat>>();
function formatterFor(
	opts: Intl.DateTimeFormatOptions,
	locale: string,
	calendar: string,
	hour12: boolean | undefined,
	decimalTime: boolean
): CalendarDateFormat {
	let byKey = formatsByOpts.get(opts);
	if (!byKey) formatsByOpts.set(opts, (byKey = new Map()));
	const key = `${locale}|${calendar}|${hour12}|${decimalTime}`;
	let format = byKey.get(key);
	if (!format) {
		const merged: Intl.DateTimeFormatOptions = { ...opts };
		if (hour12 !== undefined) merged.hour12 = hour12;
		byKey.set(key, (format = calendarDateFormat(locale, calendar, merged, { decimalTime })));
	}
	return format;
}

/** A date known only to its Gregorian year or month, as the span of the
 *  reader's calendar it covers: "2024" is the end of 1445 AH and most of 1446. */
function formatReducedPrecision(
	date: Date,
	month: number,
	opts: Intl.DateTimeFormatOptions
): string {
	const format = cachedDateTimeFormat(opts);
	if (getSettings().resolvedCalendar === 'gregory') return format.format(date);
	const end = new Date(date);
	if (month > 0) end.setUTCMonth(end.getUTCMonth() + 1);
	else end.setUTCFullYear(end.getUTCFullYear() + 1);
	end.setUTCDate(end.getUTCDate() - 1);
	return format.formatRange(date, end);
}

/**
 * Format an ISO 8601 date string as a localized date (or pass-through ISO,
 * depending on the user's date-format setting). See {@link parseIsoDate} for
 * accepted formats. Reduced-precision month/day (00) are omitted from
 * rendering; negative years render with the locale's era (locale mode) or a
 * minus sign (ISO mode).
 */
export function formatIsoDate(raw: string, monthStyle: 'long' | 'short' = 'long'): string {
	const parsed = parseIsoDate(raw);
	if (!parsed) return raw;
	const { date, month, day, isBCE, hasTime, hasSeconds } = parsed;

	if (getSettings().resolvedDateFormat === 'iso') {
		return formatIso8601(date, { month, day, hasTime, hasSeconds });
	}

	const opts: Intl.DateTimeFormatOptions = { year: 'numeric' };
	if (month > 0) opts.month = monthStyle;
	if (day > 0) opts.day = 'numeric';
	if (isBCE) opts.era = 'short';
	// Calendar-only inputs (no time component) are anchored to UTC midnight by
	// convention; render them in UTC so the encoded date isn't shifted by the
	// browser's offset. Time-bearing inputs are real instants and use local TZ.
	if (!hasTime) opts.timeZone = 'UTC';

	if (month === 0 || day === 0) return formatReducedPrecision(date, month, opts);
	const dateStr = cachedDateTimeFormat(opts).format(date);
	if (!hasTime) return dateStr;
	if (getSettings().resolvedDecimalTime) {
		return `${dateStr} ${formatDecimalTime(date, { seconds: hasSeconds })}`;
	}
	const timeOpts: Intl.DateTimeFormatOptions = {
		hour12: getSettings().resolvedHour12,
		hour: 'numeric',
		minute: '2-digit'
	};
	if (hasSeconds) timeOpts.second = '2-digit';
	const timeStr = date.toLocaleTimeString(getLocale(), timeOpts);
	return `${dateStr} ${timeStr}`;
}

/**
 * Format an IAU name-approval date, dropping the day the gazetteer invented.
 *
 * Year-only records are stamped 1 January — 87 % of the gazetteer, including
 * every one of the 7 278 features approved in the 2006 bulk pass. No real
 * dated approval falls on 1 January (the next-commonest day carries 57), so
 * the date is safe to read as year-only.
 */
export function formatApprovalDate(raw: string): string {
	return formatIsoDate(raw.endsWith('-01-01') ? raw.slice(0, 4) : raw);
}

/** A UTC time to the minute. One object, as `formatterFor` caches on identity. */
const UTC_MINUTE: Intl.DateTimeFormatOptions = {
	hour: 'numeric',
	minute: '2-digit',
	timeZone: 'UTC',
	timeZoneName: 'short'
};
const MS_PER_MINUTE = 60_000;
const SPACES = /\s/g;

/** Format a Julian Date (UTC, as the app's are: `jd.ts`) as its UTC date,
 *  localized or ISO 8601. With `time`, the UTC time to the nearest minute
 *  follows. A TDB date takes `tdbToUtc` first. */
export function formatJulianDate(jd: number, time = false): string {
	const d = jdToDate(jd);
	if (time) d.setTime(Math.round(d.getTime() / MS_PER_MINUTE) * MS_PER_MINUTE);
	const settings = getSettings();
	if (settings.resolvedDateFormat === 'iso') {
		return formatIso8601(d, { month: 1, day: 1, hasTime: time, hasSeconds: false });
	}
	const date = formatLocaleDate(d, 'short', 'UTC');
	if (!time) return date;
	const clock = formatterFor(
		UTC_MINUTE,
		getLocale(),
		settings.resolvedCalendar,
		settings.resolvedHour12,
		settings.resolvedDecimalTime
	).format(d);
	// A narrow row breaks between the date and the time only.
	return `${date.replace(SPACES, '\u00a0')} ${clock.replace(SPACES, '\u00a0')}`;
}

/**
 * Format a Julian Date as a localized date+time string, honoring the user's
 * date-format and clock settings. Used by the simulator's time bar.
 */
export function formatJulianDateTime(jd: number, opts: Intl.DateTimeFormatOptions): string {
	const d = jdToDate(jd);
	const settings = getSettings();
	if (settings.resolvedDateFormat === 'iso') {
		// Local-time ISO: yyyy-mm-dd hh:mm (24h, since ISO doesn't define a 12h form).
		const hasTime = opts.hour !== undefined || opts.minute !== undefined;
		const datePart = `${pad(d.getFullYear(), 4)}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
		if (!hasTime) return datePart;
		const timePart = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
		return `${datePart} ${timePart}`;
	}
	const hour12 = opts.hour !== undefined ? settings.resolvedHour12 : undefined;
	return formatterFor(
		opts,
		getLocale(),
		settings.resolvedCalendar,
		hour12,
		settings.resolvedDecimalTime
	).format(d);
}

/** Format a Julian Date relative to a reference JD as a localized "X ago" / "in X" string. */
export function formatJulianDateRelative(jd: number, refJd: number): string {
	return relativeDays(jd - refJd);
}

/**
 * Localized date in the short form a table column can carry ("11 Sep 2026"),
 * or ISO 8601 when the reader asked for it. Time-bearing input is a real
 * instant, so it renders in the reader's zone.
 */
export function formatIsoDateShort(raw: string): string {
	const parsed = parseIsoDate(raw);
	if (!parsed) return raw;
	const { date, month, day } = parsed;
	if (getSettings().resolvedDateFormat === 'iso') {
		return formatIso8601(date, { month, day, hasTime: false });
	}
	return formatLocaleDate(date, 'short');
}

/**
 * Localized "7 days ago" for an ISO 8601 instant. Always numeric: a freshness
 * table reads down a column, where "last month" beside "3 months ago" hides
 * the very comparison the column is for.
 */
export function formatIsoRelative(raw: string, now: number = Date.now()): string {
	const parsed = parseIsoDate(raw);
	if (!parsed) return raw;
	return relativeDays((parsed.date.getTime() - now) / 86_400_000, 'always');
}

/** Signed days as a localized "X ago" / "in X", in the coarsest unit that fits. */
function relativeDays(days: number, numeric: Intl.RelativeTimeFormatNumeric = 'auto'): string {
	const abs = Math.abs(days);
	let unit: Intl.RelativeTimeFormatUnit;
	let value: number;
	if (abs >= 365.25) {
		unit = 'year';
		value = days / 365.25;
	} else if (abs >= 30.4375) {
		unit = 'month';
		value = days / 30.4375;
	} else if (abs >= 1) {
		unit = 'day';
		value = days;
	} else if (abs >= 1 / 24) {
		unit = 'hour';
		value = days * 24;
	} else {
		unit = 'minute';
		value = days * 24 * 60;
	}
	return new Intl.RelativeTimeFormat(getLocale(), { numeric }).format(Math.round(value), unit);
}

/** A catalogue's year of discovery, made a day by a Wikidata date of the same
 *  year. The catalogue is the authority, so a date of another year is left out. */
export function sameYearDate(year: number, dates: readonly string[]): string {
	return dates.find((d) => parseIsoDate(d)?.date.getUTCFullYear() === year) ?? String(year);
}

/** A Gregorian year as a list shows it: "1801", or "467 BC" for -466. */
export function yearLabel(year: number): string {
	return year < 0 ? formatIsoDate(String(year)) : String(year);
}

/** The earliest of some dates. */
export function earliestDate(dates: readonly string[]): string | undefined {
	const time = (d: string) => parseIsoDate(d)?.date.getTime() ?? Infinity;
	return [...dates].sort((a, b) => time(a) - time(b))[0];
}
