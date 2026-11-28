/** The reading under each member's name on a Structure & Activity collection
 *  page: whatever that page ranks by. */

import type { NotableMemberEntry, MemberActivity } from '#lib/fetch/objects/object-data.ts';
import type { PropertyKind } from '#lib/state/category-config.ts';
import { formatPressure } from '#lib/format/pressure.ts';
import { formatDoseRate } from '#lib/format/radiation.ts';
import {
	fieldKindLabel,
	powerParts,
	statusLabel,
	tectonicStyleLabel,
	tidalRoleLabel,
	volcanismLabel
} from '#lib/format/activity.ts';
import { ucfirst } from '#lib/format/quantities.ts';
import { fieldReading, pressureReading, type Reading } from '#lib/format/readings.ts';
import { oceanVolume } from '../../charts/OceanVolumeChart.svelte';
import * as m from '#lib/paraglide/messages.js';

/** What each page reads off a member's activity. Keyed by property so a new
 *  collection has to name its own figure instead of falling through blank; the
 *  three pages handled above read the member's own fields, not its activity. */
const ACTIVITY_FIGURE: Record<
	PropertyKind,
	(activity: MemberActivity) => Reading | string | undefined
> = {
	atmospheres: () => undefined,
	oceans: () => undefined,
	radiation: () => undefined,
	volcanism: (activity) =>
		activity.volcanism ? ucfirst(volcanismLabel(activity.volcanism)) : undefined,
	tectonics: (activity) => tectonics(activity.tectonics),
	'magnetic-fields': (activity) => magnetism(activity.magnetism),
	'tidal-heating': (activity) => tide(activity.tidal)
};

export function propertyFigure(
	member: NotableMemberEntry,
	property: PropertyKind | null
): Reading | undefined {
	const figure = memberFigure(member, property);
	if (typeof figure !== 'string') return figure;
	return figure ? { value: figure } : undefined;
}

function memberFigure(
	member: NotableMemberEntry,
	property: PropertyKind | null
): Reading | string | undefined {
	if (member.ocean) return oceanVolume(member.ocean.volume_km3);
	const pressure = member.atmosphere_pressure;
	// A pressure with no figure shows as unknown.
	if (pressure)
		return formatPressure(pressure.pa) ? pressureReading(pressure, { card: true }) : undefined;
	if (property === 'radiation') return radiation(member.radiation);
	const activity = member.activity;
	if (!activity || !property) return undefined;
	return ACTIVITY_FIGURE[property](activity);
}

/** The field a reader could stand on the body and measure, or — where nobody
 *  has — what kind of field it is at all. */
function magnetism(field: MemberActivity['magnetism']): Reading | string | undefined {
	if (!field) return undefined;
	if (field.surface_field_t == null) return ucfirst(fieldKindLabel(field.kind));
	const upper_limit = field.surface_field_t_upper_limit;
	return fieldReading({ value: field.surface_field_t, upper_limit }, { card: true });
}

/** How the crust behaves, qualified where nobody has watched it do so —
 *  the same rule volcanism's rows follow, since six of the ten are
 *  "probable" and dropping that would make them read as observed. */
function tectonics(style: MemberActivity['tectonics']): string | undefined {
	if (!style) return undefined;
	const label = ucfirst(tectonicStyleLabel(style.style));
	if (style.status === 'active') return label;
	return m.activity_qualified({ value: label, status: statusLabel(style.status) });
}

/** The wattage where it is published, and what the tide is for that body
 *  where it is not — which is what its sources do commit to. */
function tide(tidal: MemberActivity['tidal']): string | undefined {
	if (!tidal) return undefined;
	if (tidal.power_w == null) return ucfirst(tidalRoleLabel(tidal.role));
	const reading = powerParts(tidal.power_w);
	return `${reading.value} ${reading.unit}`;
}

/** What a dosimeter would read. Every member has one — a figure is what puts
 *  a body on that page, so the row never falls back to prose. */
function radiation(entry: NotableMemberEntry['radiation']): string | undefined {
	if (!entry) return undefined;
	const dose = entry.surface_dose?.sv_per_day.value ?? entry.modelled_surface_dose?.sv_per_day;
	return dose != null ? formatDoseRate(dose) : undefined;
}
