import { CalendarDate } from '@internationalized/date';
import { fetchMetadata, majorSpan, type Metadata } from '#lib/fetch/metadata.ts';
import { jdToDate } from '#lib/time/jd.ts';

interface Range {
	min: CalendarDate;
	max: CalendarDate;
}

function localDay(date: Date): CalendarDate {
	return new CalendarDate(date.getFullYear(), date.getMonth() + 1, date.getDate());
}

/** The local days whose midnight lies in `[start, end]` (UTC JD). */
export function daysIn(start: number, end: number): Range {
	const first = jdToDate(start);
	const firstDay = localDay(first);
	const midnight = new Date(first);
	midnight.setHours(0, 0, 0, 0);
	return {
		min: midnight.getTime() < first.getTime() ? firstDay.add({ days: 1 }) : firstDay,
		max: localDay(jdToDate(end))
	};
}

/** The days of the planets' ephemeris: the dates the map has a Solar System at. */
export function pickerRangeOf(meta: Metadata): Range | null {
	const span = majorSpan(meta);
	return span && daysIn(...span);
}

let range = $state<Range | null>(null);
let asked = false;

/** The pickers' bounds. Null until the manifest is read: unbounded then. */
export function pickerRange(): Range | null {
	return range;
}

/** Read the bounds from the manifest, once. Call from the browser only. */
export function loadPickerRange(): void {
	if (asked) return;
	asked = true;
	fetchMetadata().then(
		(meta) => (range = pickerRangeOf(meta)),
		() => (asked = false)
	);
}
