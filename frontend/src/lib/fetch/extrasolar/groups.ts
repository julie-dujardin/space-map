/**
 * A group, a cluster or a supercluster of galaxies, or an association of
 * groups, of the extrasolar catalogue (`docs/export-format/extrasolar.md`,
 * "Galaxy group (table 6)").
 */

import { measured, type Measured } from './clusters';
import {
	adoptedDistance,
	figure,
	type AdoptedDistance,
	type BoundedValue,
	type MeasuredDistance,
	type Redshift
} from './galaxies';
import { CELL_COUNT, cellCentre, cellOf } from './ids';
import { GALAXY_GROUP_SLUG, memberIds, type ExtrasolarRecord } from './lookup';

/** A mass as its catalogue defines it. */
export interface GroupMass extends BoundedValue {
	/** `m500`, `virial`, `luminosity` or `m200`. */
	definition: string | null;
	source: string | null;
}

/** The Galaxy group row of a record, by column group. A group with no source is null. */
export interface GroupRow {
	/** ICRS centre, degrees. */
	ra: number | null;
	dec: number | null;
	centreSource: string | null;
	/** The members' mean redshift. */
	redshift: Redshift | null;
	/** The luminosity distance from the members with a measured distance. */
	measured: MeasuredDistance | null;
	adopted: AdoptedDistance | null;
	/** The catalogue's count of members. It counts what the catalogue saw, so
	 *  it can differ from `held`. */
	memberCount: Measured | null;
	/** The count of the members that the row lists. */
	held: number;
	/** km/s, along the line of sight. */
	velocityDispersion: Measured | null;
	/** Solar masses. */
	mass: GroupMass | null;
	/** pc. */
	r500: Measured | null;
	/** pc: the size of a supercluster or a group with no R500. */
	radius: number | null;
	/** Abell's count of members, and its richness class. */
	richness: (Measured & { class: number | null }) | null;
}

export function isGalaxyGroup(record: ExtrasolarRecord): boolean {
	return record.home === GALAXY_GROUP_SLUG;
}

/** The Galaxy group row of a record; null for a record that is no group, and
 *  where the host may not show the table. */
export function groupRow(record: ExtrasolarRecord): GroupRow | null {
	const row = record.rows.get(GALAXY_GROUP_SLUG);
	if (!row) return null;
	const z = row.number('z');
	const modulus = figure(row, 'distance_modulus');
	const mass = figure(row, 'mass');
	const richness = measured(row, 'richness', 'richness_source');
	return {
		ra: row.number('ra'),
		dec: row.number('dec'),
		centreSource: row.text('centre_source'),
		redshift:
			z === null
				? null
				: {
						z,
						error: figure(row, 'z_error'),
						frame: row.text('z_frame'),
						source: row.text('redshift_source')
					},
		measured:
			modulus === null
				? null
				: {
						modulus,
						error: figure(row, 'distance_modulus_error'),
						method: null,
						source: row.text('group_distance_source')
					},
		adopted: adoptedDistance(row),
		memberCount: measured(row, 'member_count', 'member_count_source'),
		held: memberIds(record).length,
		velocityDispersion: measured(row, 'velocity_dispersion', 'velocity_dispersion_source'),
		mass:
			mass === null
				? null
				: {
						value: mass,
						lower: figure(row, 'mass_lower'),
						upper: figure(row, 'mass_upper'),
						definition: row.text('mass_definition'),
						source: row.text('mass_source')
					},
		r500: measured(row, 'r500', 'r500_source'),
		radius: figure(row, 'radius'),
		richness: richness && { ...richness, class: row.number('richness_class') }
	};
}

/** The widest angle from the centre that the members' extent counts, degrees:
 *  a group around the Sun has members all over the sky. */
const MAX_EXTENT_DEG = 45;
/** The side of a cell, rad: the members' extent is no finer. */
const CELL_SIDE = Math.sqrt((4 * Math.PI) / CELL_COUNT);

/** The radius that a view frames a group by, pc: its R500, else its
 *  `radius`, else the angle of its farthest member from its centre at its
 *  adopted distance. The cell of a member's ID gives the member's place on the
 *  sky, so no member loads. Null where none is known. */
export function groupSize(record: ExtrasolarRecord): number | null {
	const group = groupRow(record);
	if (!group) return null;
	if (group.r500) return group.r500.value;
	if (group.radius !== null) return group.radius;
	const { ra, dec, adopted } = group;
	const members = memberIds(record);
	if (ra === null || dec === null || !adopted || members.length === 0) return null;
	const rad = Math.PI / 180;
	let widest = CELL_SIDE;
	for (const id of members) {
		const at = cellCentre(cellOf(id));
		const cos =
			Math.sin(dec * rad) * Math.sin(at.dec * rad) +
			Math.cos(dec * rad) * Math.cos(at.dec * rad) * Math.cos((at.ra - ra) * rad);
		widest = Math.max(widest, Math.acos(Math.min(1, Math.max(-1, cos))));
	}
	return adopted.pc * Math.tan(Math.min(widest, MAX_EXTENT_DEG * rad));
}
