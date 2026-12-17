/**
 * Test-only records of a resolved binary pulsar, as the export gives one
 * (`docs/export-format/extrasolar.md`, Held stars): a `binary star` point with
 * the Pulsar timing row of PSR J1012+5307, and two held stars, the pulsar and
 * its white-dwarf companion. Also the timing row alone, and a White-dwarf fit
 * row.
 */

import type { StarSystem } from '#lib/state/star-system.ts';
import {
	POINT_SOURCE_SLUG,
	PULSAR_TIMING_SLUG,
	SYSTEM_SLUG,
	WHITE_DWARF_FIT_SLUG,
	withDistanceGroup,
	type ExtrasolarRecord,
	type TableRow
} from '../lookup';
import { systemNode, type SystemNode } from '../systems';
import { pointSourceRecord, tableRow, valueColumns } from './record';
import type { ColumnSpec } from './writer';

export const POINT = 300;
export const PULSAR = 301;
export const COMPANION = 302;

const column = (
	name: string,
	type: ColumnSpec['type'],
	values: ColumnSpec['values']
): ColumnSpec => ({
	name,
	type,
	values
});

/** The Pulsar timing row of a millisecond pulsar with a helium white dwarf. */
export function timingRow(values: Record<string, number | string> = {}): TableRow {
	return tableRow(PULSAR_TIMING_SLUG, 7, [
		column('pulsar_name', 'string', ['J1012+5307']),
		column('pulsar_b_name', 'string', [null]),
		column('period', 'float64', [0.00525574901411541]),
		column('period_error', 'float32', [1.4e-17]),
		column('period_derivative', 'float32', [1.7e-20]),
		column('period_derivative_error', 'float32', [2e-24]),
		column('age', 'float32', [4.9e9]),
		column('b_surface', 'float32', [3.0e8]),
		column('edot', 'float32', [4.7e33]),
		column('dm', 'float32', [9.023]),
		column('dm_error', 'float32', [0.0005]),
		column('binary_model', 'dict', ['ELL1']),
		column('binary_period', 'float64', [0.60467271355]),
		column('projected_semi_major_axis', 'float32', [0.5818172]),
		column('eccentricity', 'float32', [1.2e-6]),
		column('companion_mass', 'float32', [0.11]),
		column('companion_type', 'dict', ['He[lcw+20]']),
		column('timing_source', 'dict', ['atnf-psrcat']),
		column('spin_source', 'dict', ['atnf-psrcat']),
		column('dispersion_source', 'dict', ['atnf-psrcat']),
		column('binary_source', 'dict', ['atnf-psrcat']),
		...valueColumns({
			distance: 1500,
			distance_method: 'ymw16',
			distance_source: 'atnf-psrcat',
			...values
		})
	]);
}

/** A White-dwarf fit row of a DA that Vincent et al. 2024 classes, with both
 *  fits. */
export function whiteDwarfFitRow(values: Record<string, number | string> = {}): TableRow {
	return tableRow(
		WHITE_DWARF_FIT_SLUG,
		9,
		valueColumns({
			pwd: 0.99,
			teff_h: 12500,
			teff_h_error: 250,
			logg_h: 8.0,
			logg_h_error: 0.05,
			mass_h: 0.6,
			mass_h_error: 0.03,
			teff_he: 12000,
			teff_he_error: 240,
			logg_he: 7.95,
			logg_he_error: 0.05,
			mass_he: 0.57,
			mass_he_error: 0.03,
			fit_source: 'gentile-fusillo-2021',
			spectral_class: 'DA',
			spectral_class_source: 'vincent-2024',
			class_basis: 'confirmed',
			class_basis_source: 'obrien-2024',
			...values
		})
	);
}

/** The System row of the point: it holds the pulsar and its companion, which
 *  is known by the timing. */
function pointSystemRow(): TableRow {
	return tableRow(SYSTEM_SLUG, 3, [
		column('point', 'bool', [true]),
		column('depth', 'int16', [0]),
		column('stars', 'int32', [2]),
		column('ra', 'float64', [153.14]),
		column('dec', 'float64', [53.12]),
		column('sources', 'list', [1]),
		column('sources.item', 'dict', ['atnf-psrcat']),
		column('tree_source', 'dict', ['star-systems']),
		column('parent', 'id', [null]),
		column('root', 'id', [POINT]),
		column('primary', 'id', [POINT]),
		column('distance', 'float64', [1500]),
		column('members', 'list', [2]),
		column('members.id', 'id', [PULSAR, COMPANION]),
		column('members.kind', 'dict', ['held star', 'held star']),
		column('members.letter', 'dict', [null, null]),
		column('members.source', 'dict', ['atnf-psrcat', 'atnf-psrcat']),
		column('members.mass', 'float32', [null, 0.11]),
		column('members.period', 'float64', [null, 0.60467271355]),
		column('members.eccentricity', 'float32', [null, 1.2e-6]),
		column('members.known', 'list', [0, 1]),
		column('members.known.item', 'dict', ['pulsar timing']),
		column('members.ids', 'cross_ids', [[], []]),
		column('tree', 'list', [3]),
		column('tree.id', 'id', [POINT, PULSAR, COMPANION]),
		column('tree.parent', 'id', [null, POINT, POINT]),
		column('tree.point', 'bool', [true, false, false]),
		column('tree.stars', 'int32', [2, 1, 1]),
		column('tree.class', 'dict', ['binary star', 'pulsar', 'white dwarf']),
		column('orbit', 'list', [null]),
		column('star', 'list', [null])
	]);
}

/** The System row of a held star of the point, from the catalogues `sources`.
 *  `assumed`: the values that a rule fills. */
function heldSystemRow(
	id: number,
	mass: number | null,
	sources: string[],
	assumed: string[]
): TableRow {
	return tableRow(SYSTEM_SLUG, 3, [
		column('point', 'bool', [false]),
		column('depth', 'int16', [1]),
		column('stars', 'int32', [1]),
		column('ra', 'float64', [153.14]),
		column('dec', 'float64', [53.12]),
		column('parent', 'id', [POINT]),
		column('root', 'id', [POINT]),
		column('primary', 'id', [null]),
		column('distance', 'float64', [null]),
		column('sources', 'list', [sources.length]),
		column('sources.item', 'dict', sources),
		column('members', 'list', [null]),
		column('tree', 'list', [null]),
		column('orbit', 'list', [null]),
		column('star', 'list', [1]),
		column('star.mass', 'float32', [mass]),
		column('star.mass_source', 'dict', [mass === null ? null : 'atnf-psrcat']),
		column('star.dominant', 'bool', [id === COMPANION]),
		column('star.dark', 'bool', [id === PULSAR]),
		column('star.references', 'list', [0]),
		...(assumed.length > 0
			? [
					column('star.assumed', 'list', [assumed.length]),
					column('star.assumed.item', 'dict', assumed)
				]
			: [])
	]);
}

/** The point: a `binary star` with the pulsar's name. Its Point source row
 *  has no distance group and reads that of its timing row. */
export function binaryPulsarPoint(): ExtrasolarRecord {
	const base = pointSourceRecord(valueColumns({ ra: 153.14, dec: 53.12 }));
	return {
		...base,
		id: POINT,
		metadata: {
			...base.metadata,
			id: POINT,
			name: 'PSR J1012+5307',
			class: 'binary star',
			classSource: 'star-systems'
		},
		rows: withDistanceGroup(
			new Map([
				[POINT_SOURCE_SLUG, base.rows.get(POINT_SOURCE_SLUG)!],
				[SYSTEM_SLUG, pointSystemRow()],
				[PULSAR_TIMING_SLUG, timingRow()]
			])
		)
	};
}

/** A held star of the point, with no name: the pulsar or its companion, of
 *  System-row `mass`. */
export function heldRecord(
	id: typeof PULSAR | typeof COMPANION,
	sources: string[] = [],
	mass: number | null = id === PULSAR ? null : 0.11,
	assumed: string[] = []
): ExtrasolarRecord {
	const base = binaryPulsarPoint();
	return {
		...base,
		id,
		metadata: {
			...base.metadata,
			id,
			name: null,
			class: id === PULSAR ? 'pulsar' : 'white dwarf',
			system: POINT,
			parent: POINT
		},
		rows: new Map([[SYSTEM_SLUG, heldSystemRow(id, mass, sources, assumed)]]),
		home: SYSTEM_SLUG
	};
}

/** The system of the point, as `loadSystem` gives it. */
export function binaryPulsarSystem(): StarSystem {
	const point = systemNode(binaryPulsarPoint())!;
	const held = (id: typeof PULSAR | typeof COMPANION): [number, SystemNode] => [
		id,
		systemNode(heldRecord(id))!
	];
	return {
		root: point,
		name: 'PSR J1012+5307',
		nodes: new Map([[POINT, point], held(PULSAR), held(COMPANION)]),
		names: new Map([
			[POINT, 'PSR J1012+5307'],
			[PULSAR, 'PSR J1012+5307'],
			[COMPANION, 'PSR J1012+5307 white dwarf']
		]),
		planets: new Map()
	};
}
