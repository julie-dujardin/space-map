/** What a surface map is called: its kind, and its own name. */

import { LAYER_KINDS, type LayerFields } from '#lib/fetch/surface-maps.ts';
import * as m from '#lib/paraglide/messages.js';
import { ucfirst } from './quantities.ts';

const KIND_LABELS: Record<(typeof LAYER_KINDS)[number], () => string> = {
	visible: m.surface_map_kind_visible,
	ultraviolet: m.surface_map_kind_ultraviolet,
	infrared: m.surface_map_kind_infrared,
	radar: m.surface_map_kind_radar,
	composition: m.surface_map_kind_composition,
	relief: m.surface_map_kind_relief,
	fields: m.surface_map_kind_fields,
	geology: m.surface_map_kind_geology,
	historical: m.surface_map_kind_historical
};

/** The kinds of a layer with their labels, in the order that a list shows them. */
export const MAP_KINDS: readonly (readonly [string, () => string])[] = LAYER_KINDS.map(
	(kind) => [kind, KIND_LABELS[kind]] as const
);

/** Two worlds can have maps of one name. Each has its own slug where the hint
 *  differs: it says when the map was made, or how to read it there. */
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
	['thermal-inertia-bennu', m.surface_map_name_thermal_inertia],
	['viking-colour', m.surface_map_name_viking_colour],
	['methane-ice', m.surface_map_name_methane_ice],
	['nitrogen-ice', m.surface_map_name_nitrogen_ice],
	['carbon-monoxide-ice', m.surface_map_name_carbon_monoxide_ice],
	['water-ice', m.surface_map_name_water_ice],
	['water-ice-charon', m.surface_map_name_water_ice],
	['methane-band', m.surface_map_name_methane_band],
	['methane-band-saturn', m.surface_map_name_methane_band],
	['ultraviolet', m.surface_map_name_ultraviolet],
	['near-infrared-uranus', m.surface_map_name_near_infrared],
	['near-infrared-neptune', m.surface_map_name_near_infrared],
	['bouguer-gravity', m.surface_map_name_bouguer_gravity],
	['magnetic-field', m.surface_map_name_magnetic_field],
	['hydrogen', m.surface_map_name_hydrogen],
	['hydrogen-ceres', m.surface_map_name_hydrogen],
	['hydrogen-vesta', m.surface_map_name_hydrogen],
	['crustal-thickness', m.surface_map_name_crustal_thickness],
	['crustal-thickness-earth', m.surface_map_name_crustal_thickness],
	['iron', m.surface_map_name_iron],
	['titanium', m.surface_map_name_titanium],
	['iron-detailed', m.surface_map_name_iron_detailed],
	['plagioclase', m.surface_map_name_plagioclase],
	['optical-maturity', m.surface_map_name_optical_maturity],
	['magnetic-field-strength', m.surface_map_name_magnetic_field_strength],
	['magnetic-anomaly', m.surface_map_name_magnetic_anomaly],
	['core-magnetic-field', m.surface_map_name_core_magnetic_field],
	['sea-floor-age', m.surface_map_name_sea_floor_age],
	['geologic-map', m.surface_map_name_geologic_map],
	['cassini-1679', m.surface_map_name_cassini_1679],
	['mayer-mondscharte', m.surface_map_name_mayer_mondscharte],
	['schiaparelli-1889', m.surface_map_name_schiaparelli_1889],
	['usaf-chart-1962', m.surface_map_name_usaf_chart_1962],
	['lunar-charts-lmp', m.surface_map_name_lunar_charts_lmp],
	['hubble-2003', m.surface_map_name_hubble_2003]
]);

/** What a layer measures, where its name says less or is too long for a legend. */
const MEASURES = new Map([
	['gravity', m.surface_map_measure_gravity],
	['thorium', m.surface_map_measure_thorium],
	['radar', m.surface_map_measure_radar],
	['ultraviolet', m.surface_map_measure_ultraviolet],
	['near-infrared-uranus', m.surface_map_measure_near_infrared],
	['near-infrared-neptune', m.surface_map_measure_near_infrared],
	['bouguer-gravity', m.surface_map_measure_bouguer_gravity],
	['hydrogen', m.surface_map_measure_hydrogen],
	['hydrogen-ceres', m.surface_map_measure_hydrogen_ceres],
	['hydrogen-vesta', m.surface_map_measure_hydrogen],
	['carbon-monoxide-ice', m.surface_map_measure_carbon_monoxide_ice],
	['crustal-thickness', m.surface_map_measure_crustal_thickness],
	['crustal-thickness-earth', m.surface_map_measure_crustal_thickness],
	['magnetic-field', m.surface_map_measure_magnetic_field],
	['magnetic-field-strength', m.surface_map_measure_magnetic_field_strength],
	['magnetic-anomaly', m.surface_map_measure_magnetic_anomaly],
	['core-magnetic-field', m.surface_map_measure_magnetic_field],
	['iron', m.surface_map_measure_iron],
	['iron-detailed', m.surface_map_measure_iron],
	['titanium', m.surface_map_measure_titanium]
]);

const HINTS = new Map([
	['elevation', m.surface_map_hint_elevation],
	['gravity', m.surface_map_hint_gravity],
	['thorium', m.surface_map_hint_thorium],
	['rock-abundance', m.surface_map_hint_rock_abundance],
	['thermal-inertia', m.surface_map_hint_thermal_inertia],
	['thermal-inertia-bennu', m.surface_map_hint_thermal_inertia_bennu],
	['emissivity', m.surface_map_hint_emissivity],
	['radar', m.surface_map_hint_radar],
	['methane-band', m.surface_map_hint_methane_band],
	['methane-band-saturn', m.surface_map_hint_methane_band_saturn],
	['ultraviolet', m.surface_map_hint_ultraviolet],
	['near-infrared-uranus', m.surface_map_hint_near_infrared_uranus],
	['near-infrared-neptune', m.surface_map_hint_near_infrared_neptune],
	['methane-ice', m.surface_map_hint_methane_ice],
	['nitrogen-ice', m.surface_map_hint_nitrogen_ice],
	['carbon-monoxide-ice', m.surface_map_hint_carbon_monoxide_ice],
	['water-ice', m.surface_map_hint_water_ice],
	['water-ice-charon', m.surface_map_hint_water_ice_charon],
	['bouguer-gravity', m.surface_map_hint_bouguer_gravity],
	['magnetic-field', m.surface_map_hint_magnetic_field],
	['hydrogen', m.surface_map_hint_hydrogen],
	['hydrogen-ceres', m.surface_map_hint_hydrogen_ceres],
	['hydrogen-vesta', m.surface_map_hint_hydrogen_vesta],
	['crustal-thickness', m.surface_map_hint_crustal_thickness],
	['crustal-thickness-earth', m.surface_map_hint_crustal_thickness_earth],
	['iron', m.surface_map_hint_iron],
	['titanium', m.surface_map_hint_titanium],
	['iron-detailed', m.surface_map_hint_iron_detailed],
	['plagioclase', m.surface_map_hint_plagioclase],
	['optical-maturity', m.surface_map_hint_optical_maturity],
	['magnetic-field-strength', m.surface_map_hint_magnetic_field_strength],
	['magnetic-anomaly', m.surface_map_hint_magnetic_anomaly],
	['core-magnetic-field', m.surface_map_hint_core_magnetic_field],
	['sea-floor-age', m.surface_map_hint_sea_floor_age],
	['colour-ratio', m.surface_map_hint_colour_ratio],
	['enhanced-colour', m.surface_map_hint_enhanced_colour],
	['geologic-map', m.surface_map_hint_geologic_map]
]);

const ENDS = new Map([
	['dark', m.surface_map_end_dark],
	['bright', m.surface_map_end_bright],
	['less', m.surface_map_end_less],
	['more', m.surface_map_end_more],
	['weaker', m.surface_map_end_weaker],
	['stronger', m.surface_map_end_stronger],
	['weathered', m.surface_map_end_weathered],
	['fresh', m.surface_map_end_fresh]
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
