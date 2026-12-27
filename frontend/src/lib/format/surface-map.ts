/** What a surface map is called: its kind, and its own name. */

import type { LayerFields } from '#lib/fetch/surface-maps.ts';
import * as m from '#lib/paraglide/messages.js';
import { ucfirst } from './quantities.ts';

/** The kinds of a layer, in the order that a list shows them. */
export const MAP_KINDS: readonly (readonly [string, () => string])[] = [
	['visible', m.surface_map_kind_visible],
	['ultraviolet', m.surface_map_kind_ultraviolet],
	['infrared', m.surface_map_kind_infrared],
	['radar', m.surface_map_kind_radar],
	['composition', m.surface_map_kind_composition],
	['relief', m.surface_map_kind_relief],
	['fields', m.surface_map_kind_fields],
	['geology', m.surface_map_kind_geology],
	['historical', m.surface_map_kind_historical]
];

const NAMES = new Map([
	['elevation', m.surface_map_name_elevation],
	['emissivity', m.surface_map_name_emissivity],
	['enhanced-colour', m.surface_map_name_enhanced_colour],
	['gravity', m.surface_map_name_gravity],
	['thorium', m.surface_map_name_thorium],
	['rock-abundance', m.surface_map_name_rock_abundance],
	['radar', m.surface_map_name_radar],
	['colour-ratio', m.surface_map_name_colour_ratio],
	['night-infrared', m.surface_map_name_night_infrared],
	['day-infrared', m.surface_map_name_day_infrared],
	['thermal-inertia', m.surface_map_name_thermal_inertia],
	['viking-colour', m.surface_map_name_viking_colour],
	['methane-ice', m.surface_map_name_methane_ice],
	['methane-band', m.surface_map_name_methane_band],
	['geologic-map', m.surface_map_name_geologic_map],
	['cassini-1679', m.surface_map_name_cassini_1679],
	['mayer-mondscharte', m.surface_map_name_mayer_mondscharte],
	['schiaparelli-1889', m.surface_map_name_schiaparelli_1889],
	['usaf-chart-1962', m.surface_map_name_usaf_chart_1962],
	['lunar-charts-lmp', m.surface_map_name_lunar_charts_lmp],
	['hubble-2003', m.surface_map_name_hubble_2003]
]);

/** What a layer measures, where its name says less. */
const MEASURES = new Map([
	['gravity', m.surface_map_measure_gravity],
	['thorium', m.surface_map_measure_thorium],
	['radar', m.surface_map_measure_radar],
	['methane-band', m.surface_map_measure_methane_band]
]);

const HINTS = new Map([
	['elevation', m.surface_map_hint_elevation],
	['gravity', m.surface_map_hint_gravity],
	['thorium', m.surface_map_hint_thorium],
	['rock-abundance', m.surface_map_hint_rock_abundance],
	['thermal-inertia', m.surface_map_hint_thermal_inertia],
	['emissivity', m.surface_map_hint_emissivity],
	['radar', m.surface_map_hint_radar],
	['methane-band', m.surface_map_hint_methane_band],
	['methane-ice', m.surface_map_hint_methane_ice],
	['colour-ratio', m.surface_map_hint_colour_ratio],
	['enhanced-colour', m.surface_map_hint_enhanced_colour],
	['geologic-map', m.surface_map_hint_geologic_map]
]);

const ENDS = new Map([
	['dark', m.surface_map_end_dark],
	['bright', m.surface_map_end_bright]
]);

/** An export can be newer than this build: a slug with no label shows as its
 *  own words. */
function labelOf(labels: ReadonlyMap<string, () => string>, slug: string): string {
	return labels.get(slug)?.() ?? ucfirst(slug.replaceAll('-', ' '));
}

export function layerMapName({ name }: Pick<LayerFields, 'name'>): string {
	return labelOf(NAMES, name);
}

/** The title of the layer's legend: what the colours measure. */
export function layerMeasure(slug: string): string {
	return MEASURES.get(slug)?.() ?? layerMapName({ name: slug });
}

/** One line on what the layer shows; undefined for one with no text. */
export function layerHint(slug: string): string | undefined {
	return HINTS.get(slug)?.();
}

/** The word at an end of a scale that has no numbers. */
export function scaleEndLabel(slug: string): string {
	return labelOf(ENDS, slug);
}
