/** The line under a timeline entry's name. The name itself is the leg's, from
 *  `leg-labels`, so the timeline and the Δv ladder cannot drift apart. */

import { dotted, ltrIsolate, quantityIsolate } from '#lib/format/bidi.ts';
import { formatKm } from '#lib/format/distance.ts';
import { formatDurationNarrow } from '#lib/format/duration.ts';
import * as m from '#lib/paraglide/messages.js';
import { formatDegrees } from '#lib/format/quantities.ts';
import { formatDv, formatEndOrbit, shipDuration } from '#lib/travel/format.ts';
import type { TimelineEntry } from '#lib/travel/timeline.ts';

/** LTR because RTL would reorder signs and spans. The line wraps, and not
 *  between a figure and its unit. */
function figure(text: string): string {
	return ltrIsolate(text.replaceAll(' ', '\u00a0'));
}

/** Where it happens, what it costs, and how long it takes on each clock.
 *  A duration is words with figures, so it runs in the direction of its words. */
export function entryDetail(entry: TimelineEntry): string {
	const parts: string[] = [];
	if (entry.bodyName) parts.push(entry.bodyName);
	if (entry.orbit) {
		parts.push(figure(formatEndOrbit(entry.orbit.shape, entry.orbit.bodyRadiusKm)));
	}
	if (entry.altitudeKm !== undefined) parts.push(figure(formatKm(entry.altitudeKm)));
	if (entry.turnDeg) parts.push(figure(formatDegrees(entry.turnDeg)));
	if (entry.dvKms > 0) parts.push(figure(formatDv(entry.dvKms)));
	if (entry.absorbedKms) parts.push(figure(formatDv(entry.absorbedKms)));
	if (entry.days > 0) parts.push(formatDurationNarrow(entry.days));
	const ship = shipDuration(entry.days, entry.shipDays);
	if (ship) parts.push(m.travel_clock_ship({ value: quantityIsolate(ship) }));
	// The aero legs already say the atmosphere did it in their own names.
	if (entry.aerobraked && entry.kind !== 'aero-pass' && entry.kind !== 'aerobrake') {
		parts.push(m.travel_aerobraked());
	}
	return dotted(parts);
}
