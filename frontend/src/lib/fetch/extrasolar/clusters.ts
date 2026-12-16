/**
 * A star cluster or an association of the extrasolar catalogue
 * (`docs/export-format/extrasolar.md`, "Population (table 5)").
 */

import { adoptedDistance, figure, type AdoptedDistance } from './galaxies';
import { POPULATION_SLUG, type ExtrasolarRecord, type TableRow } from './lookup';

/** A value with its 1σ error and the source of its column group. */
export interface Measured {
	value: number;
	error: number | null;
	source: string | null;
}

/** A cluster's age, Myr: a value with its error, or a range or a limit with
 *  no value. An export older than the bounds has none. */
export interface ClusterAge extends Omit<Measured, 'value'> {
	value: number | null;
	lower: number | null;
	upper: number | null;
}

/** The radii of a cluster, pc. */
export interface ClusterRadii {
	core: number | null;
	/** Holds half the members. */
	half: number | null;
	/** Holds half the light. */
	halfLight: number | null;
	tidal: number | null;
	source: string | null;
}

/** The Population row of a cluster, by column group. A group with no source is null. */
export interface ClusterRow {
	/** ICRS centre, degrees. */
	ra: number | null;
	dec: number | null;
	positionSource: string | null;
	/** The catalogue distance, pc, and how it was found. */
	distance: (Measured & { method: string | null }) | null;
	adopted: AdoptedDistance | null;
	/** The members' mean parallax, mas. */
	parallax: Measured | null;
	/** The members' mean proper motion, mas/yr; `pmra` on ra·cos dec. */
	pmra: Measured | null;
	pmdec: Measured | null;
	/** km/s. */
	radialVelocity: Measured | null;
	radii: ClusterRadii | null;
	/** The major axis on the sky, arcmin, where no radius in pc is given. */
	diameter: Measured | null;
	age: ClusterAge | null;
	/** [Fe/H], dex. */
	metallicity: Measured | null;
	/** A_V, mag. */
	extinction: Measured | null;
	/** Solar masses. */
	mass: Measured | null;
	/** Integrated apparent V, mag. */
	integratedV: Measured | null;
	/** Apparent G of the summed flux of the listed members, mag. */
	membersG: Measured | null;
	/** The catalogue's count, also of the members with no ID. */
	memberCount: Measured | null;
}

export function isCluster(record: ExtrasolarRecord): boolean {
	return record.home === POPULATION_SLUG;
}

/** `name` with its `{name}_error` column, under the source column `source`. */
export function measured(row: TableRow, name: string, source: string): Measured | null {
	const value = figure(row, name);
	if (value === null) return null;
	return { value, error: figure(row, `${name}_error`), source: row.text(source) };
}

function age(row: TableRow): ClusterAge | null {
	const [value, lower, upper] = ['age', 'age_lower', 'age_upper'].map((name) => figure(row, name));
	if (value === null && lower === null && upper === null) return null;
	const error = value === null ? null : figure(row, 'age_error');
	return { value, error, lower, upper, source: row.text('age_source') };
}

function radii(row: TableRow): ClusterRadii | null {
	const [core, half, halfLight, tidal] = [
		'radius_core',
		'radius_50',
		'radius_half_light',
		'radius_tidal'
	].map((name) => figure(row, name));
	if ([core, half, halfLight, tidal].every((r) => r === null)) return null;
	return { core, half, halfLight, tidal, source: row.text('radii_source') };
}

/** The Population row of a record; null for a record that is no cluster, and
 *  where the host may not show the table. */
export function clusterRow(record: ExtrasolarRecord): ClusterRow | null {
	const row = record.rows.get(POPULATION_SLUG);
	if (!row) return null;
	const distance = measured(row, 'distance', 'distance_source');
	return {
		ra: row.number('ra'),
		dec: row.number('dec'),
		positionSource: row.text('position_source'),
		distance: distance && { ...distance, method: row.text('distance_method') },
		adopted: adoptedDistance(row),
		parallax: measured(row, 'parallax', 'motion_source'),
		pmra: measured(row, 'pmra', 'motion_source'),
		pmdec: measured(row, 'pmdec', 'motion_source'),
		radialVelocity: measured(row, 'radial_velocity', 'radial_velocity_source'),
		radii: radii(row),
		diameter: measured(row, 'diameter', 'shape_source'),
		age: age(row),
		metallicity: measured(row, 'metallicity', 'metallicity_source'),
		extinction: measured(row, 'extinction', 'extinction_source'),
		mass: measured(row, 'mass', 'mass_source'),
		integratedV: measured(row, 'integrated_v_mag', 'brightness_source'),
		membersG: measured(row, 'integrated_g_mag', 'member_brightness_source'),
		memberCount: measured(row, 'member_count', 'member_count_source')
	};
}

/** The radius that a view frames a cluster by, pc, as the render trees'
 *  `size`: the half-member radius, else the half-light one, else half the
 *  diameter at the adopted distance. Null for none. */
export function clusterSize(row: ClusterRow): number | null {
	const radius = row.radii?.half ?? row.radii?.halfLight ?? null;
	if (radius !== null) return radius;
	if (!row.diameter || !row.adopted) return null;
	return ((row.diameter.value / 120) * Math.PI * row.adopted.pc) / 180;
}
