/**
 * TEST DATA, not an export: a star system with a black hole, as the files of
 * the extrasolar export hold one (`docs/export-format/extrasolar.md`), for the
 * unit tests and the system mode of `/debug/black-hole`. The scene reads it
 * through the export's own reader.
 *
 * The values are Gaia BH1's (El-Badry et al. 2023, MNRAS 518, 1057, table 1):
 * a G dwarf and a 9.62 M☉ black hole, held stars of the Gaia point. The IDs
 * and the cell are made up. The scene elements `orbit.i`, `orbit.om` and
 * `orbit.w` repeat the sky-plane angles: the export turns them to the
 * ecliptic, and this fixture does not.
 */
import { Container, KIND_SPLIT, KIND_TILE } from '#lib/fetch/extrasolar/container.ts';
import type { ExtrasolarMetadata, ExtrasolarTable } from '#lib/fetch/extrasolar/files.ts';
import { ExtrasolarLookup } from '#lib/fetch/extrasolar/lookup.ts';
import {
	encode,
	tileInfoBytes,
	type ColumnSpec
} from '#lib/fetch/extrasolar/__fixtures__/writer.ts';
import type { DiskRecord } from '#lib/scene/black-hole/disk.ts';

const CELL = 123_456;
const id = (serial: number, table: number) => serial * 2 ** 29 + table * 2 ** 24 + CELL;

/** The Gaia point, a `binary star`: the root of the system. */
export const BH1_POINT = id(4001, 1);
/** The G dwarf, a held star. */
export const BH1_STAR = id(4001, 3);
/** The black hole, a held star. */
export const BH1_HOLE = id(4002, 3);

export const BH1 = {
	holeMass: 9.62,
	starMass: 0.93,
	/** Solar radii. */
	starRadius: 0.99,
	starTeff: 5850,
	/** Days. */
	period: 185.59,
	/** AU. */
	semiMajorAxis: 1.4,
	eccentricity: 0.451,
	/** JD of a periastron. */
	periastron: 2457387.9,
	/** Pc. */
	distance: 480,
	gMag: 13.77
} as const;

const TOKEN = 'bh1testdata00000';
const REFERENCE = {
	source: 'literature',
	reference: 'el_badry_2023a',
	short: 'El-Badry et al. 2023',
	title: 'A Sun-like star orbiting a black hole (MNRAS 518, 1057)',
	url: 'https://doi.org/10.1093/mnras/stac3140'
};

function table(slug: string, number: number | null): ExtrasolarTable {
	return {
		number,
		token: TOKEN,
		split: `${slug}/split.bin.gz`,
		tile: `${slug}/{level}/{pixel}.bin.gz`,
		max_rows: 10,
		rows: 0,
		tiles: 12,
		columns: []
	};
}

const column = (
	name: string,
	type: ColumnSpec['type'],
	values: ColumnSpec['values']
): ColumnSpec => ({ name, type, values });

function metadataTile(): Uint8Array {
	return encode(
		KIND_TILE,
		TOKEN,
		3,
		[
			column('id', 'id', [BH1_POINT, BH1_STAR, BH1_HOLE]),
			column('name', 'string', ['Gaia BH1', 'Gaia BH1 A', 'Gaia BH1 B']),
			column('name_source', 'dict', ['literature', 'literature', 'literature']),
			column('class', 'dict', ['binary star', 'star', 'black hole']),
			column('class_source', 'dict', ['literature', 'literature', 'literature']),
			column('cross_ids', 'cross_ids', [
				[{ catalogue: 'gaia', release: 'dr3', catalogueId: '4373465352415301632' }],
				[],
				[]
			]),
			column('mask', 'uint32', [2 | 8, 8, 8]),
			column('system', 'id', [null, BH1_POINT, BH1_POINT]),
			column('object', 'bool', [false, false, false]),
			column('alias_target', 'id', [null, null, null]),
			column('spectral_type', 'string', [null, null, null]),
			column('radius', 'float32', [null, BH1.starRadius, null]),
			column('radius_source', 'dict', [null, 'literature', null])
		],
		tileInfoBytes(0, 0, 0)
	);
}

function pointTile(): Uint8Array {
	return encode(
		KIND_TILE,
		TOKEN,
		1,
		[
			column('id', 'id', [BH1_POINT]),
			column('ra', 'float64', [262.17121]),
			column('dec', 'float64', [-0.58109]),
			column('parallax', 'float32', [2.09]),
			column('parallax_error', 'float32', [0.02]),
			column('astrometry_source', 'dict', ['gaia-dr4']),
			column('phot_g_mean_mag', 'float32', [BH1.gMag]),
			column('teff', 'float32', [BH1.starTeff])
		],
		tileInfoBytes(0, 0, 1)
	);
}

/** The columns of a disk on the hole's row that `holeDisk` reads. */
function diskColumns(disk: DiskRecord, node: number | null): ColumnSpec[] {
	return [
		column('disk', 'list', [null, null, 1]),
		column('disk.state', 'dict', [disk.state]),
		column('disk.inner_radius', 'float64', [disk.innerKm]),
		column('disk.outer_radius', 'float64', [disk.outerKm]),
		column('disk.inclination', 'float32', [disk.inclination]),
		column('disk.position_angle', 'float32', [node]),
		column('disk.position_angle_source', 'dict', [disk.nodeSource]),
		column('disk.abs_mag', 'float32', [disk.absMag]),
		column('disk.assumed', 'list', [disk.assumed.length]),
		column('disk.assumed.item', 'dict', [...disk.assumed]),
		column('disk.references', 'list', [disk.references.length]),
		...(['source', 'reference', 'short', 'title', 'url'] as const).map((field) =>
			column(
				`disk.references.${field}`,
				field === 'reference' ? 'string' : 'dict',
				disk.references.map((paper) => paper[field])
			)
		)
	];
}

/** The rows of the point, the star and the hole. A value list follows the
 *  rows, or the items of the list before it. */
function systemTile(holeMass: number | null, disk: ColumnSpec[]): Uint8Array {
	const { period, semiMajorAxis: a, eccentricity: e } = BH1;
	return encode(
		KIND_TILE,
		TOKEN,
		3,
		[
			column('id', 'id', [BH1_POINT, BH1_STAR, BH1_HOLE]),
			column('point', 'bool', [true, false, false]),
			column('depth', 'int16', [0, 1, 1]),
			column('stars', 'int32', [2, 1, 1]),
			column('ra', 'float64', [262.17121, 262.17121, 262.17121]),
			column('dec', 'float64', [-0.58109, -0.58109, -0.58109]),
			column('label', 'string', [null, 'A', 'B']),
			column('spectral_type', 'string', [null, null, null]),
			column('evidence', 'dict', ['literature', null, null]),
			column('sources', 'list', [1, 0, 0]),
			column('sources.item', 'dict', ['literature']),
			column('tree_source', 'dict', ['star-systems', 'star-systems', 'star-systems']),
			column('parent', 'id', [null, BH1_POINT, BH1_POINT]),
			column('root', 'id', [BH1_POINT, BH1_POINT, BH1_POINT]),
			column('primary', 'id', [BH1_POINT, null, null]),
			column('distance', 'float64', [BH1.distance, BH1.distance, BH1.distance]),
			column('members', 'list', [2, 0, 0]),
			column('members.id', 'id', [BH1_STAR, BH1_HOLE]),
			column('members.kind', 'dict', ['held star', 'held star']),
			column('members.letter', 'dict', ['A', 'B']),
			column('members.inner', 'string', [null, null]),
			column('members.label', 'string', [null, null]),
			column('members.source', 'dict', ['literature', 'literature']),
			column('members.spectral_type', 'string', [null, null]),
			column('members.v_mag', 'float32', [null, null]),
			column('members.g_mag', 'float32', [null, null]),
			column('members.mass', 'float32', [BH1.starMass, holeMass]),
			column('members.separation', 'float64', [null, null]),
			column('members.position_angle', 'float32', [null, null]),
			column('members.period', 'float64', [null, period]),
			column('members.eccentricity', 'float32', [null, e]),
			column('members.semi_major_axis', 'float32', [null, null]),
			column('members.known', 'list', [0, 1]),
			column('members.known.item', 'dict', ['astrometric orbit']),
			column('members.ids', 'cross_ids', [[], []]),
			column('tree', 'list', [3, null, null]),
			column('tree.id', 'id', [BH1_POINT, BH1_STAR, BH1_HOLE]),
			column('tree.parent', 'id', [null, BH1_POINT, BH1_POINT]),
			column('tree.point', 'bool', [true, false, false]),
			column('tree.stars', 'int32', [2, 1, 1]),
			column('tree.class', 'dict', ['binary star', 'star', 'black hole']),
			column('tree.label', 'string', [null, 'A', 'B']),
			column('orbit', 'list', [1, null, null]),
			column('orbit.first', 'int8', [0]),
			column('orbit.second', 'int8', [1]),
			column('orbit.a', 'float64', [a]),
			column('orbit.e', 'float64', [e]),
			column('orbit.i', 'float64', [126.6]),
			column('orbit.om', 'float64', [97.8]),
			column('orbit.w', 'float64', [192.8]),
			column('orbit.ma', 'float64', [0]),
			column('orbit.n', 'float64', [360 / period]),
			column('orbit.epoch', 'float64', [BH1.periastron]),
			column('orbit.phase', 'dict', ['periastron']),
			column('orbit.period', 'float64', [period]),
			column('orbit.semi_major_axis', 'float64', [a]),
			column('orbit.semi_major_axis_arcsec', 'float64', [null]),
			column('orbit.eccentricity', 'float64', [e]),
			column('orbit.inclination', 'float64', [126.6]),
			column('orbit.node', 'float64', [97.8]),
			column('orbit.node_ascending', 'bool', [true]),
			column('orbit.arg_periastron', 'float64', [192.8]),
			column('orbit.periastron_time', 'float64', [BH1.periastron]),
			column('orbit.barycentre', 'float64', [
				holeMass === null ? 0 : holeMass / (holeMass + BH1.starMass)
			]),
			column('orbit.centre', 'dict', ['barycentre']),
			column('orbit.mass_ratio_source', 'dict', ['literature']),
			column('orbit.period_source', 'dict', ['literature']),
			column('orbit.semi_major_axis_source', 'dict', ['literature']),
			column('orbit.eccentricity_source', 'dict', ['literature']),
			column('orbit.inclination_source', 'dict', ['literature']),
			column('orbit.node_source', 'dict', ['literature']),
			column('orbit.arg_periastron_source', 'dict', ['literature']),
			column('orbit.epoch_source', 'dict', ['literature']),
			column('orbit.assumed', 'list', [0]),
			column('orbit.assumed.item', 'dict', []),
			column('orbit.computed', 'list', [0]),
			column('orbit.computed.item', 'dict', []),
			column('orbit.references', 'list', [1]),
			column('orbit.references.source', 'dict', [REFERENCE.source]),
			column('orbit.references.reference', 'string', [REFERENCE.reference]),
			column('orbit.references.short', 'dict', [REFERENCE.short]),
			column('orbit.references.title', 'dict', [REFERENCE.title]),
			column('orbit.references.url', 'dict', [REFERENCE.url]),
			column('star', 'list', [null, 1, 1]),
			column('star.mass', 'float32', [BH1.starMass, holeMass]),
			column('star.mass_source', 'dict', ['literature', holeMass === null ? null : 'literature']),
			column('star.radius', 'float32', [BH1.starRadius, null]),
			column('star.radius_source', 'dict', ['literature', null]),
			column('star.host_radius_error', 'float32', [null, null]),
			column('star.teff', 'float32', [BH1.starTeff, null]),
			column('star.teff_source', 'dict', ['literature', null]),
			column('star.metallicity', 'float32', [null, null]),
			column('star.metallicity_source', 'dict', [null, null]),
			column('star.logg', 'float32', [null, null]),
			column('star.logg_source', 'dict', [null, null]),
			column('star.age', 'float32', [null, null]),
			column('star.age_source', 'dict', [null, null]),
			column('star.spectral_type', 'string', ['dG', null]),
			column('star.spectral_type_source', 'dict', ['literature', null]),
			column('star.references', 'list', [1, 1]),
			column('star.references.source', 'dict', [REFERENCE.source, REFERENCE.source]),
			column('star.references.reference', 'string', [REFERENCE.reference, REFERENCE.reference]),
			column('star.references.short', 'dict', [REFERENCE.short, REFERENCE.short]),
			column('star.references.title', 'dict', [REFERENCE.title, REFERENCE.title]),
			column('star.references.url', 'dict', [REFERENCE.url, REFERENCE.url]),
			column('star.dominant', 'bool', [true, false]),
			column('star.class_basis', 'dict', [null, 'confirmed']),
			column('star.dark', 'bool', [false, true]),
			...disk
		],
		tileInfoBytes(0, 0, 3)
	);
}

/** A lookup over the fixture's files. `holeMass`: null for a hole whose row
 *  has no mass. `disk`: a disk on the hole's row, its position angle `node`
 *  where that is not the disk's own. */
export function gaiaBh1Lookup(
	holeMass: number | null = BH1.holeMass,
	disk: DiskRecord | null = null,
	node: number | null | undefined = disk?.positionAngle
): ExtrasolarLookup {
	const meta: ExtrasolarMetadata = {
		format: 1,
		exported: '',
		registry: { ingest: 1, host: 'test' },
		tables: {
			metadata: table('metadata', null),
			'point-source': table('point-source', 1),
			system: table('system', 3)
		},
		trees: {},
		credits: []
	};
	// Every pixel a leaf: the tile of a cell is its level-0 pixel.
	const split = encode(KIND_SPLIT, TOKEN, 12, [column('split', 'bits', new Array(12).fill(false))]);
	const payloads: Record<string, Uint8Array> = {
		'metadata/split.bin.gz': split,
		'point-source/split.bin.gz': split,
		'system/split.bin.gz': split,
		'metadata/0/0.bin.gz': metadataTile(),
		'point-source/0/0.bin.gz': pointTile(),
		'system/0/0.bin.gz': systemTile(holeMass, disk ? diskColumns(disk, node ?? null) : [])
	};
	return new ExtrasolarLookup({
		metadata: async () => meta,
		file: async (path) => new Container(payloads[path].slice().buffer),
		allowed: () => true
	});
}
