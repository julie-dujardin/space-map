import * as m from '#lib/paraglide/messages.js';
import type { GroupRecord } from '#lib/fetch/groups/details.ts';
import {
	formatMeasuredQuantity,
	joinParts,
	powerOfTen,
	sigFigures
} from '#lib/format/quantities.ts';
import {
	fieldReading,
	lengthReading,
	solarMassReading,
	starTemperatureReading,
	type Reading
} from '#lib/format/readings.ts';
import { formatPeriod } from '#lib/format/duration.ts';
import { spinRate } from './star/compact-rows';

const FIGURES = 3;

/** A spin period in s, in ms under a second, as the object page gives it. */
function spinReading(seconds: number): Reading {
	const ms = seconds < 1;
	return {
		value: joinParts({
			value: sigFigures(ms ? seconds * 1000 : seconds, FIGURES),
			unit: ms ? m.symbol_millisecond() : m.symbol_second()
		}),
		tooltip: spinRate(seconds)
	};
}

/** A value too wide for SI prefixes, as a power of ten. */
function powerReading(value: number, unit: string): string {
	return formatMeasuredQuantity({
		value,
		unit,
		power: powerOfTen(value, FIGURES),
		maxSignificantDigits: FIGURES
	});
}

const FAMILIES: Record<string, () => string> = {
	'white-dwarf': m.star_class_white_dwarf,
	'neutron-star': m.star_class_neutron_star,
	'black-hole': m.star_class_black_hole
};

/** The label of each record, and the reading of its value in the unit that
 *  the export gives it. */
const RECORDS: Record<string, { label: () => string; read: (value: number) => Reading }> = {
	nearest: { label: m.group_stat_nearest, read: (pc) => lengthReading(pc, { card: true }) },
	hottest: { label: m.group_stat_hottest, read: starTemperatureReading },
	most_massive: {
		label: m.group_stat_most_massive,
		read: (sun) => solarMassReading({ value: sun }, { card: true })
	},
	lightest: {
		label: m.group_stat_lightest,
		read: (sun) => solarMassReading({ value: sun }, { card: true })
	},
	fastest_spin: { label: m.group_stat_fastest_spin, read: spinReading },
	slowest_spin: { label: m.group_stat_slowest_spin, read: spinReading },
	strongest_field: {
		label: m.group_stat_strongest_field,
		read: (tesla) => ({
			value: powerReading(tesla, m.symbol_tesla()),
			tooltip: fieldReading({ value: tesla }).tooltip
		})
	},
	shortest_orbit: {
		label: m.group_stat_shortest_orbit,
		read: (days) => ({ value: formatPeriod(days, FIGURES) })
	},
	most_massive_compact: {
		label: m.group_stat_most_massive,
		read: (sun) => ({
			...solarMassReading({ value: sun }, { card: true }),
			definition: m.tooltip_group_stat_compact_mass()
		})
	},
	largest: { label: m.group_stat_largest, read: (pc) => lengthReading(pc, { card: true }) },
	brightest_halpha: {
		label: m.group_stat_brightest_halpha,
		read: (wm2) => ({ value: powerReading(wm2, m.symbol_watt_per_square_metre()) })
	}
};

/** The label of a record card and the reading of its value; null for a
 *  record that this client does not know. The compact-object page notes the
 *  family of each nearest member: "Nearest white dwarf" does not fit a third
 *  of the drawer as a label. */
export function recordReading(
	record: GroupRecord
): { label: string; reading: Reading; note?: string } | null {
	const found = RECORDS[record.record];
	if (!found) return null;
	const note = record.family ? FAMILIES[record.family]?.() : undefined;
	return { label: found.label(), reading: found.read(record.value), note };
}
