import { toast } from 'svelte-sonner';
import * as m from '#lib/paraglide/messages.js';
import { formatJulianDate } from '#lib/format/date.ts';
import { getLocale } from '#lib/paraglide/runtime.js';
import {
	READ_MS,
	endLastingToast,
	forgetClosedToast,
	showLastingToast
} from '#lib/lasting-toast.ts';
import type { Impression, Notice, OutOfRangeNotice, UncoveredBodies } from '#lib/scene/notice.ts';

/** Names shown in full on a line; past this many, the rest are counted. */
const NAMES_SHOWN = 3;

/** "Puck, Cordelia and Ophelia", or "Puck, Cordelia, Ophelia and 4 more". */
function nameList(names: string[]): string {
	const shown =
		names.length <= NAMES_SHOWN + 1
			? names
			: [
					...names.slice(0, NAMES_SHOWN),
					m.out_of_range_more({ count: names.length - NAMES_SHOWN })
				];
	return new Intl.ListFormat(getLocale(), { type: 'conjunction' }).format(shown);
}

function bodiesLine(group: UncoveredBodies): string {
	const names = nameList(group.names);
	if (group.side === 'outside') return m.out_of_range_bodies_outside({ names });
	const date = formatJulianDate(group.jd);
	return group.side === 'after'
		? m.out_of_range_bodies_after({ names, date })
		: m.out_of_range_bodies_before({ names, date });
}

function outOfRangeLines(notice: OutOfRangeNotice): string[] {
	const lines: string[] = [];
	if (notice.focusedOutOfRange) lines.push(m.out_of_range_selected());
	const sat = notice.satellites;
	if (sat?.side === 'after') {
		lines.push(m.out_of_range_satellites_after({ date: formatJulianDate(sat.jd) }));
	} else if (sat?.side === 'gap') {
		lines.push(m.out_of_range_satellites_outside());
	}
	const major = notice.majorBodies;
	if (major?.side === 'after') {
		lines.push(m.out_of_range_major_bodies_after({ date: formatJulianDate(major.jd) }));
	} else if (major?.side === 'before') {
		lines.push(m.out_of_range_major_bodies_before({ date: formatJulianDate(major.jd) }));
	}
	for (const group of notice.bodies) lines.push(bodiesLine(group));
	return lines;
}

/** The page's arrival toast for an object with no place at this date, which a
 *  later date can make false. */
export const UNPLACED_TOAST = 'object-unplaced';

/** Says that the map changed the date, on an arrival or at an edge of the data. */
export function showClockMoved(name: string, from: number, to: number): void {
	toast.info(m.clock_moved_title(), {
		id: 'clock-moved',
		description: m.clock_moved_body({
			name,
			from: formatJulianDate(from),
			to: formatJulianDate(to)
		}),
		duration: READ_MS
	});
}

/** The notices shown as toasts. The page shows an artist's impression in a box. */
type ToastNotice = Exclude<Notice, Impression>;
type ToastTopic = ToastNotice['topic'];

/** What is out of range: the selected body, and the other kinds by side. A closed
 *  notice returns for a new one, not for each moon the running clock takes past
 *  its kernel. */
function outOfRangeKinds(notice: OutOfRangeNotice): string[] {
	const kinds: string[] = [];
	if (notice.focusedOutOfRange) kinds.push(`selected ${notice.focusedOutOfRange}`);
	if (notice.satellites) kinds.push(`satellites ${notice.satellites.side}`);
	if (notice.majorBodies) kinds.push(`major-bodies ${notice.majorBodies.side}`);
	for (const group of notice.bodies) kinds.push(`bodies ${group.side}`);
	return kinds;
}

/** Core notices as lasting toasts, keyed by topic. */
export function showNotice(notice: ToastNotice): void {
	switch (notice.topic) {
		case 'out-of-range':
			if (!notice.focusedOutOfRange) endLastingToast(UNPLACED_TOAST);
			showLastingToast('warning', notice.topic, m.out_of_range_title(), {
				description: outOfRangeLines(notice).join('\n'),
				about: outOfRangeKinds(notice)
			});
			return;
		case 'coverage-pause': {
			const { name } = notice;
			const date = formatJulianDate(notice.jd);
			if (notice.asked !== undefined) {
				showClockMoved(name, notice.asked, notice.jd);
				return;
			}
			showLastingToast('info', notice.topic, m.coverage_pause_title(), {
				description:
					notice.direction === 'forward'
						? m.coverage_pause_forward({ name, date })
						: m.coverage_pause_backward({ name, date })
			});
		}
	}
}

/** The reader moved the clock to another date: a closed notice returns if
 *  something else is out of range there. */
export function noticeDateJump(): void {
	forgetClosedToast('out-of-range');
}

export function dismissNotice(topic: ToastTopic): void {
	if (topic === 'out-of-range') endLastingToast(UNPLACED_TOAST);
	endLastingToast(topic);
}
