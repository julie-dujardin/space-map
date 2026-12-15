/**
 * A galaxy of the extrasolar catalogue (`docs/export-format/extrasolar.md`,
 * "Redshift (table 4)"). Its home row holds what a galaxy catalogue gives. Its
 * object entry adds `facts`, the values that no catalogue gives
 * (`docs/export-format/objects.md`).
 */

import type { ExtrasolarMetadata } from './files';
import { tableOf } from './ids';
import {
	BLACK_HOLE_MASS_SLUG,
	REDSHIFT_SLUG,
	type ExtrasolarRecord,
	type TableRow
} from './lookup';

/** Significant figures a float32 column holds: 5.04e10 reads back 50400002048. */
const FLOAT32_DIGITS = 7;

/** A value with the bounds that its source gives. */
export interface BoundedValue {
	value: number;
	lower: number | null;
	upper: number | null;
}

/** The distance at which the export draws an object (`adopted_distance`):
 *  comoving, in pc, with its 1σ error, and the candidate that gives it. */
export interface AdoptedDistance {
	pc: number;
	/** Null where the source states none and its method has no typical error. */
	error: number | null;
	method: string | null;
}

/** A magnitude with its 1σ error. */
export interface Magnitude {
	mag: number;
	error: number | null;
	/** The photometry misses part of the light. */
	partial: boolean;
	source: string | null;
}

/** The Redshift row of a galaxy, by column group. A group with no source is null. */
export interface GalaxyRow {
	/** ICRS place of the galaxy's point at the render epoch, degrees. */
	ra: number | null;
	dec: number | null;
	positionSource: string | null;
	/** From the Sun to the point, pc: a distance of the galaxy list. */
	distance: BoundedValue | null;
	distanceMethod: string | null;
	adopted: AdoptedDistance | null;
	/** Years. */
	lightTravelTime: number | null;
	redshift: Redshift | null;
	/** A measured luminosity distance of one method. */
	measured: MeasuredDistance | null;
	w1: Magnitude | null;
	v: Magnitude | null;
	shape: Shape | null;
	/** The revised Hubble type, as published. */
	morphologicalType: string | null;
	morphologySource: string | null;
	/** Solar masses. */
	stellarMass: BoundedValue | null;
	/** M200, solar masses. */
	totalMass: BoundedValue | null;
	/** Solar masses per year. */
	starFormationRate: BoundedValue | null;
	/** A bar of SAB or stronger. */
	bar: KindFlag | null;
	/** An inner, outer or nuclear ring or pseudoring. */
	ring: KindFlag | null;
	interacting: KindFlag | null;
	inVoid: KindFlag | null;
	/** The optical class of the nucleus: `seyfert`, `seyfert-<type>` or `liner`. */
	activityClass: string | null;
	/** A radio galaxy (`fr-i`, `fr-ii`, `radio-galaxy`) or a blazar (`bl-lac`,
	 *  `fsrq`, `blazar` of uncertain type). */
	radioClass: string | null;
	/** The absolute V of a dwarf of the Local Volume Database, Vega mag. */
	absoluteV: number | null;
}

/** A yes or no of a kind catalogue, with the catalogue that gives it. */
export interface KindFlag {
	value: boolean;
	source: string | null;
}

/** A redshift as its source gives it. */
export interface Redshift {
	z: number;
	error: number | null;
	/** `heliocentric` or `cmb`. */
	frame: string | null;
	source: string | null;
}

export interface MeasuredDistance {
	/** Mag. */
	modulus: number;
	error: number | null;
	method: string | null;
	source: string | null;
}

/** What a galaxy's `diameter` measures: the major axis at the isophote of
 *  25 mag/arcsec² in B (D25) or in r, or of 26.5 in B (Holmberg); the LVG's
 *  size of a dwarf at a level fainter than the Holmberg isophote; 2MASS's
 *  total extent in Ks; twice the half-light radius. */
export const DIAMETER_DEFINITIONS = [
	'd25',
	'd25-r',
	'holmberg',
	'below-holmberg',
	'total-ks',
	'half-light'
] as const;
export type DiameterDefinition = (typeof DIAMETER_DEFINITIONS)[number];

/** The size and orientation on the sky. */
export interface Shape {
	/** Major axis, arcmin. */
	diameter: number;
	/** Null where the row gives none that this client knows. */
	definition: DiameterDefinition | null;
	axisRatio: number | null;
	/** Degrees east of north. */
	positionAngle: number | null;
	/** Degrees from face-on. */
	inclination: number | null;
	source: string | null;
}

/** The column groups of the Redshift row, as the object entry's `references` names them. */
export type GalaxyGroup =
	| 'position'
	| 'distance'
	| 'morphology'
	| 'stellar_mass'
	| 'total_mass'
	| 'star_formation_rate';

export function isGalaxy(record: ExtrasolarRecord): boolean {
	return record.home === REDSHIFT_SLUG;
}

/** A column at the figures it holds: a float32 without its float64 residue. */
export function figure(row: TableRow, name: string): number | null {
	const value = row.number(name);
	if (value === null || row.container.type(name) !== 'float32') return value;
	return Number(value.toPrecision(FLOAT32_DIGITS));
}

function bounded(row: TableRow, name: string): BoundedValue | null {
	const value = figure(row, name);
	if (value === null) return null;
	return { value, lower: figure(row, `${name}_lower`), upper: figure(row, `${name}_upper`) };
}

/** The member of a galaxy that is its central black hole: the one whose ID
 *  has its home in the Black-hole mass table. Null for none. */
export function centralHoleId(
	members: readonly number[],
	meta: Pick<ExtrasolarMetadata, 'tables'>
): number | null {
	const table = meta.tables[BLACK_HOLE_MASS_SLUG]?.number;
	return table == null ? null : (members.find((id) => tableOf(id) === table) ?? null);
}

/** The adopted distance of a Redshift, Population, Galaxy group or
 *  Black-hole mass row; null where it has no candidate. */
export function adoptedDistance(row: TableRow): AdoptedDistance | null {
	const pc = row.number('adopted_distance');
	if (pc === null || !(pc > 0)) return null;
	return {
		pc,
		error: row.number('adopted_distance_error'),
		method: row.text('adopted_method')
	};
}

function magnitude(row: TableRow, band: string): Magnitude | null {
	const mag = figure(row, `${band}_mag`);
	if (mag === null) return null;
	return {
		mag,
		error: figure(row, `${band}_mag_error`),
		partial: row.flag(`${band}_partial`) === true,
		source: row.text(`${band}_source`)
	};
}

function kindFlag(row: TableRow, name: string, group: string): KindFlag | null {
	const value = row.flag(name);
	return value === null ? null : { value, source: row.text(`${group}_source`) };
}

function redshift(row: TableRow): Redshift | null {
	const z = row.number('z');
	if (z === null) return null;
	return {
		z,
		error: figure(row, 'z_error'),
		frame: row.text('z_frame'),
		source: row.text('redshift_source')
	};
}

/** The Redshift row of a record; null for a record that is no galaxy, and
 *  where the host may not show the table. */
export function galaxyRow(record: ExtrasolarRecord): GalaxyRow | null {
	const row = record.rows.get(REDSHIFT_SLUG);
	if (!row) return null;
	const modulus = figure(row, 'distance_modulus');
	return {
		ra: row.number('ra'),
		dec: row.number('dec'),
		positionSource: row.text('position_source'),
		distance: bounded(row, 'distance'),
		distanceMethod: row.text('distance_method'),
		adopted: adoptedDistance(row),
		lightTravelTime: row.number('light_travel_time'),
		redshift: redshift(row),
		measured:
			modulus === null
				? null
				: {
						modulus,
						error: figure(row, 'distance_modulus_error'),
						method: row.text('measured_distance_method'),
						source: row.text('measured_distance_source')
					},
		w1: magnitude(row, 'w1'),
		v: magnitude(row, 'v'),
		shape: galaxyShape(row),
		morphologicalType: row.text('morphological_type'),
		morphologySource: row.text('morphology_source'),
		stellarMass: bounded(row, 'stellar_mass'),
		totalMass: bounded(row, 'total_mass'),
		starFormationRate: bounded(row, 'star_formation_rate'),
		bar: kindFlag(row, 'bar', 'bar'),
		ring: kindFlag(row, 'ring', 'ring'),
		interacting: kindFlag(row, 'interacting', 'interaction'),
		inVoid: kindFlag(row, 'in_void', 'void'),
		activityClass: row.text('activity_class'),
		radioClass: row.text('radio_class'),
		absoluteV: figure(row, 'absolute_v_mag')
	};
}

/** The shape sources whose diameter the export turns into a half-light
 *  radius, so that the galaxy has a sprite (`HALF_LIGHT_PER_RADIUS` in
 *  `export/extrasolar/galaxy_tree.py`). */
const SPRITE_SHAPE_SOURCES = new Set(['hecate', 'ned-lvs', 'lvg', 'lvdb', 'desi-dr1']);

/** The shape of a galaxy that draws as a sprite; null for one drawn as a point. */
export function spriteShape(record: ExtrasolarRecord): Shape | null {
	if (!isGalaxy(record)) return null;
	const row = record.rows.get(REDSHIFT_SLUG);
	const shape = row ? galaxyShape(row) : null;
	return shape?.source && SPRITE_SHAPE_SOURCES.has(shape.source) ? shape : null;
}

/** The size and orientation on the sky of a Redshift row; null with no diameter. */
export function galaxyShape(row: TableRow): Shape | null {
	const diameter = figure(row, 'diameter');
	if (diameter === null) return null;
	const definition = row.text('diameter_definition');
	return {
		diameter,
		definition: DIAMETER_DEFINITIONS.find((known) => known === definition) ?? null,
		axisRatio: figure(row, 'axis_ratio'),
		positionAngle: figure(row, 'position_angle'),
		inclination: figure(row, 'inclination'),
		source: row.text('shape_source')
	};
}

/** How many objects of each kind the app holds; null for a kind with none. */
export interface CatalogueCounts {
	stars: number | null;
	starSystems: number | null;
	planets: number | null;
}

/** The counts of /about/data, from its kinds: the Sun and its planets are in
 *  them, and the census of the extrasolar export has neither. */
export function catalogueCounts(kinds: readonly { id: string; count: number }[]): CatalogueCounts {
	const count = (id: string) => kinds.find((kind) => kind.id === id)?.count ?? null;
	return { stars: count('star'), starSystems: count('star_system'), planets: count('planet') };
}
