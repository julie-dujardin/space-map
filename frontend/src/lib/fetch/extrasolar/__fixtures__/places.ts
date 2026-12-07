/**
 * Test-only places beyond a star: a galaxy of the galaxy catalogues, a
 * globular cluster and a cluster of galaxies, each a record of its home row
 * as the export writes it (`docs/export-format/extrasolar.md`, tables 4 to 6).
 * The values are rounded from their catalogues.
 */

import type { ExtrasolarCredit } from '../files';
import {
	GALAXY_GROUP_SLUG,
	POPULATION_SLUG,
	REDSHIFT_SLUG,
	type ExtrasolarRecord
} from '../lookup';
import { tableRow } from './record';
import { idOf } from './synthetic';
import type { ColumnSpec } from './writer';

export const ANDROMEDA = idOf(1, 4);
export const TUCANAE = idOf(0, 5);
export const VIRGO = idOf(0, 6);
/** The listed members of the two clusters. */
export const TUCANAE_MEMBERS = [idOf(5, 1), idOf(6, 1)];
export const VIRGO_MEMBERS = [idOf(2, 4), idOf(3, 4), idOf(4, 4)];
/** Andromeda's satellites and star cluster, brightest first as the export
 *  writes them: M 32, M 110 and G1. */
export const ANDROMEDA_MEMBERS = [idOf(7, 4), idOf(8, 4), idOf(7, 5)];

type Value = number | string | boolean | null;

const TABLES: Record<string, number> = {
	[REDSHIFT_SLUG]: 4,
	[POPULATION_SLUG]: 5,
	[GALAXY_GROUP_SLUG]: 6
};

/** A float64 where the export writes one, a float32 for any other number. */
const FLOAT64 = new Set(['ra', 'dec', 'z', 'adopted_distance', 'light_travel_time']);

function columns(values: Record<string, Value>): ColumnSpec[] {
	return Object.entries(values).map(([name, value]) => ({
		name,
		type:
			typeof value === 'string'
				? 'dict'
				: typeof value === 'boolean'
					? 'bool'
					: FLOAT64.has(name)
						? 'float64'
						: name === 'member_count' || name === 'richness_class'
							? 'int32'
							: 'float32',
		values: [value]
	}));
}

function members(ids: number[]): ColumnSpec[] {
	return [
		{ name: 'members', type: 'list', values: [ids.length] },
		{ name: 'members.item', type: 'id', values: ids }
	];
}

export const ANDROMEDA_COLUMNS = [
	...columns({
		ra: 10.6847,
		dec: 41.26875,
		position_source: 'hecate',
		z: -0.001001,
		z_error: 0.000013,
		z_frame: 'heliocentric',
		redshift_source: 'ned-lvs',
		v_mag: 3.44,
		v_mag_error: 0.04,
		v_source: 'lvdb',
		w1_mag: 0.72,
		w1_mag_error: 0.02,
		w1_partial: true,
		w1_source: 'hecate',
		diameter: 190.5,
		axis_ratio: 0.32,
		position_angle: 35,
		inclination: 77,
		diameter_definition: 'd25',
		shape_source: 'hecate',
		morphological_type: 'SA(s)b',
		morphology_source: 'hecate',
		adopted_distance: 765000,
		adopted_distance_error: 11000,
		adopted_method: 'cepheid',
		light_travel_time: 2_495_000
	}),
	...members(ANDROMEDA_MEMBERS)
];

export const TUCANAE_COLUMNS = [
	...columns({
		ra: 6.02379,
		dec: -72.08131,
		position_source: 'baumgardt',
		distance: 4521,
		distance_error: 31,
		distance_method: 'parallax',
		distance_source: 'baumgardt',
		parallax: 0.232,
		parallax_error: 0.009,
		pmra: 5.252,
		pmra_error: 0.021,
		pmdec: -2.551,
		pmdec_error: 0.021,
		motion_source: 'baumgardt',
		radial_velocity: -17.45,
		radial_velocity_error: 0.16,
		radial_velocity_source: 'baumgardt',
		radius_core: 0.36,
		radius_half_light: 4.15,
		radius_tidal: 56.1,
		radii_source: 'harris',
		age: 11800,
		age_source: 'baumgardt',
		metallicity: -0.72,
		metallicity_error: 0.02,
		metallicity_source: 'harris',
		extinction: 0.12,
		extinction_source: 'harris',
		mass: 895000,
		mass_error: 6000,
		mass_source: 'baumgardt',
		integrated_v_mag: 3.95,
		brightness_source: 'harris',
		member_count: 46_123,
		member_count_source: 'baumgardt',
		adopted_distance: 4521,
		adopted_distance_error: 31,
		adopted_method: 'parallax'
	}),
	...members(TUCANAE_MEMBERS)
];

export const VIRGO_COLUMNS = [
	...columns({
		ra: 187.70593,
		dec: 12.39112,
		centre_source: 'abell-aco',
		z: 0.0036,
		z_error: 0.00009,
		z_frame: 'cmb',
		redshift_source: 'tully-2015',
		distance_modulus: 31.09,
		distance_modulus_error: 0.05,
		group_distance_source: 'cosmicflows-4-groups',
		member_count: 1386,
		member_count_source: 'tully-2015',
		velocity_dispersion: 757,
		velocity_dispersion_source: 'tully-2015',
		mass: 6.3e14,
		mass_lower: 5.1e14,
		mass_upper: 7.4e14,
		mass_definition: 'virial',
		mass_source: 'tully-2015',
		r500: 774000,
		r500_source: 'mcxc-ii',
		richness: 88,
		richness_class: 1,
		richness_source: 'abell-aco',
		adopted_distance: 16_500_000,
		adopted_distance_error: 800_000,
		adopted_method: 'measured'
	}),
	...members(VIRGO_MEMBERS)
];

function record(
	id: number,
	name: string,
	cls: string,
	home: string,
	columnSpecs: ColumnSpec[],
	credits: ExtrasolarCredit[]
): ExtrasolarRecord {
	return {
		id,
		metadata: {
			id,
			name,
			nameSource: null,
			class: cls,
			classSource: null,
			crossIds: [],
			mask: 0,
			system: null,
			parent: null,
			families: 0n,
			familiesEstimated: 0n,
			compactFamilies: 0n,
			compactFamiliesEstimated: 0n,
			galaxyFamilies: 0n,
			galaxyFamiliesEstimated: 0n,
			spectralType: null,
			radius: null,
			object: false,
			aliasTarget: null
		},
		rows: new Map([[home, tableRow(home, TABLES[home], columnSpecs)]]),
		home,
		credits
	};
}

export const andromedaRecord = (
	columnSpecs = ANDROMEDA_COLUMNS,
	credits: ExtrasolarCredit[] = []
) => record(ANDROMEDA, 'Andromeda Galaxy', 'galaxy', REDSHIFT_SLUG, columnSpecs, credits);

export const tucanaeRecord = (columnSpecs = TUCANAE_COLUMNS, credits: ExtrasolarCredit[] = []) =>
	record(TUCANAE, '47 Tucanae', 'globular cluster', POPULATION_SLUG, columnSpecs, credits);

export const virgoRecord = (columnSpecs = VIRGO_COLUMNS, credits: ExtrasolarCredit[] = []) =>
	record(VIRGO, 'Virgo Cluster', 'galaxy cluster', GALAXY_GROUP_SLUG, columnSpecs, credits);
