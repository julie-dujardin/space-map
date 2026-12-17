/** The words and the axis of the value charts of a kind page
 *  (`value_charts`, docs/export-format/groups.md). */

import * as m from '#lib/paraglide/messages.js';
import type { BinnedChart, ValueChart, ValueUnit } from '#lib/fetch/groups/details.ts';
import { ageParts } from '#lib/format/age.ts';
import { quantityIsolate } from '#lib/format/bidi.ts';
import { SUN_WORDS } from '#lib/format/light.ts';
import {
	earthRatioSpan,
	formatSpan,
	joinParts,
	scientificNotation,
	sigFigures,
	type Parts
} from '#lib/format/quantities.ts';
import { powerOfTenLabel } from '#lib/charts/scatter-scale.ts';
import { discoveryMethodHint, discoveryMethodLabel } from '../sections/planet/planet-rows.ts';

/** The title of each chart. A key that is not here is from a newer export,
 *  and its chart is not drawn. */
const TITLES: Record<string, () => string> = {
	white_dwarf_mass: m.group_chart_mass,
	black_hole_mass: m.group_chart_mass,
	ulx_peak_luminosity: m.group_chart_peak_luminosity,
	galaxy_light_travel_time: m.group_chart_light_travel_time,
	nebula_size: m.group_chart_size,
	white_dwarf_class: m.group_chart_spectral_class,
	x_ray_binary_compact_object: m.group_chart_compact_object,
	x_ray_binary_variability: m.group_chart_variability,
	nebula_opacity_class: m.group_chart_opacity_class,
	star_system_size: m.group_chart_stars_per_system,
	planet_discovery_method: m.group_chart_detection_method
};

function words(map: Record<string, () => string>): (label: string) => string | undefined {
	return (label) => map[label]?.();
}

/** The words of the labels of a chart, where they are not shown as they are:
 *  a spectral class, an opacity class and a star count are. */
const LABELS: Record<string, (label: string) => string | undefined> = {
	white_dwarf_class: words({ other: m.group_chart_other }),
	x_ray_binary_compact_object: words({
		'black-hole': m.star_class_black_hole,
		'neutron-star': m.star_class_neutron_star,
		unknown: m.unknown
	}),
	x_ray_binary_variability: words({
		transient: m.group_chart_transient,
		persistent: m.group_chart_persistent
	}),
	planet_discovery_method: discoveryMethodLabel
};

/** What a label of a chart is, for a tooltip. */
const HINTS: Record<string, (label: string) => string | undefined> = {
	white_dwarf_class: words({
		DA: m.group_chart_hint_da,
		DB: m.group_chart_hint_db,
		DC: m.group_chart_hint_dc,
		DO: m.group_chart_hint_do,
		DQ: m.group_chart_hint_dq,
		DZ: m.group_chart_hint_dz
	}),
	x_ray_binary_compact_object: words({
		'black-hole': m.group_chart_hint_black_hole,
		'neutron-star': m.group_chart_hint_neutron_star,
		unknown: m.group_chart_hint_compact_unknown
	}),
	x_ray_binary_variability: words({
		transient: m.group_chart_hint_transient,
		persistent: m.group_chart_hint_persistent
	}),
	nebula_opacity_class: (label) => m.group_chart_hint_opacity_class({ level: label }),
	planet_discovery_method: discoveryMethodHint
};

export function chartHint(chart: ValueChart, label: string): string | undefined {
	return HINTS[chart.key]?.(label);
}

export function chartTitle(chart: ValueChart): string | undefined {
	return TITLES[chart.key]?.();
}

export function chartLabel(chart: ValueChart, label: string): string {
	return LABELS[chart.key]?.(label) ?? label;
}

export function isBinned(chart: ValueChart): chart is BinnedChart {
	return 'edges' in chart;
}

/** The unit beside the title. Times carry theirs on each figure. */
export function unitSymbol(unit: ValueUnit): string | undefined {
	// The span beside the title is LTR. The isolate keeps the order of an RTL text.
	if (unit === 'solar_mass') return quantityIsolate(m.group_chart_sun_scale());
	if (unit === 'watt') return m.symbol_watt();
	if (unit === 'light_year') return m.symbol_light_year();
	return undefined;
}

/** "10⁶" for a power of ten far from 1, else three figures, in scientific
 *  notation far from 1. */
function figure(v: number): string {
	return powerOfTenLabel(v) ?? (v >= 1e5 || v < 1e-2 ? scientificNotation(v, 3) : sigFigures(v, 3));
}

function parts(unit: ValueUnit, v: number): Parts {
	return unit === 'year' ? ageParts(v) : { value: figure(v), unit: unitSymbol(unit) ?? '' };
}

/** The text of an edge under the axis. */
export function edgeText(unit: ValueUnit, v: number): string {
	return unit === 'year' ? joinParts(ageParts(v)) : figure(v);
}

/** The values of a bin, for its tooltip. */
export function binText(unit: ValueUnit, lo: number, hi: number): string {
	if (unit === 'solar_mass') return earthRatioSpan(lo, hi, { words: SUN_WORDS });
	return formatSpan(parts(unit, lo), parts(unit, hi));
}

/** How many bars of a linear axis one label spans: round multiples of the
 *  bin width. */
const LINEAR_STEPS = [1, 2, 4, 5, 10, 20, 40, 50, 100];

/** The edges that the axis labels, about `max` of them, by index: edge i
 *  starts bin i, and the last edge ends the last bin. A log axis labels its
 *  decades, else every few edges; a linear axis labels round values. */
export function edgeTicks(chart: BinnedChart, max = 6): number[] {
	const bins = chart.counts.map((_, i) => i);
	if (chart.scale === 'log') {
		const edges = chart.edges.map((_, i) => i);
		const power = (i: number) => Math.log10(chart.edges[i]);
		const decades = edges.filter((i) => Math.abs(power(i) - Math.round(power(i))) < 1e-6);
		if (decades.length >= 2) {
			const every = Math.ceil(decades.length / max);
			return decades.filter((i) => Math.round(power(i)) % every === 0);
		}
		const every = Math.ceil(edges.length / max);
		return edges.filter((i) => i % every === 0);
	}
	const width = chart.edges[1] - chart.edges[0];
	const round = (every: number) =>
		bins.filter((i) => Math.round(chart.edges[i] / width) % every === 0);
	const every = LINEAR_STEPS.find((k) => round(k).length <= max);
	return every === undefined ? [0] : round(every);
}
