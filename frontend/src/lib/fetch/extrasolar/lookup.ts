/**
 * The records of one extrasolar ID (`docs/export-format/extrasolar.md`,
 * "Lookup of an ID").
 *
 * The ID names its home table and its cell. The split tables of Metadata and
 * of the home table give the tile of the cell in each, and the two tiles are
 * fetched together. No Metadata row: the ID is not live. An alias row names
 * the live ID. The mask names the other tables with a row, at the same cell,
 * fetched in parallel.
 *
 * Split tables are kept per table token; tiles and results in small LRUs. A
 * failed fetch is not kept, so the next lookup tries again.
 */

import type { Container, CrossId } from './container';
import {
	extrasolarAllowed,
	extrasolarPath,
	extrasolarPermanent,
	fetchExtrasolarFile,
	fetchExtrasolarMetadata,
	type ExtrasolarCredit,
	type ExtrasolarMetadata,
	type ExtrasolarTable
} from './files';
import { FIRST_TABLE, LAST_TABLE, cellOf, parseExtrasolarId, tableOf } from './ids';
import { SplitTree, findId } from './split';
import { LruPromiseCache } from '#lib/fetch/position/cache.ts';

export const METADATA_SLUG = 'metadata';

/** Where a star's radius comes from (`docs/export-format/extrasolar.md`, "Radius"). */
export type StarRadiusSource =
	| 'literature'
	| 'jmdc'
	| 'literature-relation'
	| 'nasa-exoplanet-archive'
	| 'exoplanet-eu'
	| 'open-exoplanet-catalogue'
	| 'gaia-dr4-flame'
	| 'gaia-dr4-flame-spec'
	| 'gaia-dr4-gspphot';

/** The one radius that every view draws and shows for a star. */
export interface StarRadius {
	/** Nominal solar radii, with the digits of its source. */
	solar: number;
	source: StarRadiusSource;
}

/** A row of the Metadata table. */
export interface MetadataRow {
	id: number;
	name: string | null;
	nameSource: string | null;
	class: string | null;
	classSource: string | null;
	crossIds: CrossId[];
	/** Bit n is set when data table n has a row for the ID. */
	mask: number;
	/** The root of the ID's star system; null for a root and for an ID in no system. */
	system: number | null;
	/** The next place up in the tree of galaxies, clusters and nebulae: a
	 *  satellite's host, a galaxy's group, a star's cluster, a part's whole
	 *  nebula. Null at the top. */
	parent: number | null;
	/** The published star families: bit n is entry n of `families` in
	 *  `metadata.json`. 0 where the tile has no such column. */
	families: bigint;
	/** The families that only an estimate gives. */
	familiesEstimated: bigint;
	/** The published compact-object families: bit n is entry n of
	 *  `compact_families` in `metadata.json`. 0 where the tile has no such
	 *  column. */
	compactFamilies: bigint;
	compactFamiliesEstimated: bigint;
	/** The published galaxy families: bit n is entry n of `galaxy_families`
	 *  in `metadata.json`. 0 where the tile has no such column. */
	galaxyFamilies: bigint;
	/** The galaxy families that only an estimate gives. */
	galaxyFamiliesEstimated: bigint;
	/** The MK spectral type that gives the star families; null for none. */
	spectralType: string | null;
	/** Null for a star with none, a resolved node, and a point whose dominant
	 *  held star stands for it. Any other point of several stars keeps the
	 *  radius it was measured at, since no one star can take its light. */
	radius: StarRadius | null;
	/** True when the site's object bundles hold an entry for the ID: its
	 *  names in other languages, its Wikidata and Wikipedia text, the papers
	 *  of its values. */
	object: boolean;
	/** The live ID of an alias; null for a live ID. */
	aliasTarget: number | null;
}

/** One row of a data table, read by column name. */
export class TableRow {
	constructor(
		readonly slug: string,
		readonly table: ExtrasolarTable,
		readonly container: Container,
		readonly row: number
	) {}

	has(name: string): boolean {
		return this.container.has(name);
	}

	/** A numeric column; null for no value, a NaN included. */
	number(name: string): number | null {
		const c = this.container;
		if (!c.has(name) || !c.isValid(name, this.row)) return null;
		let value: number;
		switch (c.type(name)) {
			case 'float32':
				value = c.float32(name)[this.row];
				break;
			case 'float64':
				value = c.float64(name)[this.row];
				break;
			case 'int8':
				value = c.int8(name)[this.row];
				break;
			case 'int16':
				value = c.int16(name)[this.row];
				break;
			case 'int32':
				value = c.int32(name)[this.row];
				break;
			case 'uint8':
				value = c.uint8(name)[this.row];
				break;
			case 'uint16':
				value = c.uint16(name)[this.row];
				break;
			case 'uint32':
				value = c.uint32(name)[this.row];
				break;
			case 'id':
				value = c.ids(name)[this.row];
				break;
			default:
				throw new Error(`${this.slug}.${name} is not a number column`);
		}
		return Number.isNaN(value) ? null : value;
	}

	/** A string or dictionary column. */
	text(name: string): string | null {
		const c = this.container;
		if (!c.has(name)) return null;
		const type = c.type(name);
		if (type === 'dict') return c.dict(name).get(this.row);
		if (type === 'string') return c.strings(name).get(this.row);
		throw new Error(`${this.slug}.${name} is not a text column`);
	}

	flag(name: string): boolean | null {
		const c = this.container;
		if (!c.has(name) || !c.isValid(name, this.row)) return null;
		return c.bool(name)[this.row] === 1;
	}

	/** A `uint64` column, exact past 2^53. */
	bigint(name: string): bigint | null {
		const c = this.container;
		if (!c.has(name) || !c.isValid(name, this.row)) return null;
		return c.uint64(name)[this.row];
	}

	/** A `float32_list` column, as a view on the tile; NaN entries stay. */
	floats(name: string): Float32Array | null {
		const c = this.container;
		if (!c.has(name)) return null;
		return c.float32List(name).get(this.row);
	}

	/** A `cross_ids` column; empty for a null row. */
	crossIds(name: string): CrossId[] {
		return this.container.crossIds(name).get(this.row) ?? [];
	}
}

/** The distance group of Point source. */
const DISTANCE_GROUP = new Set([
	'distance',
	'distance_lower',
	'distance_upper',
	'distance_method',
	'distance_source'
]);

/** Where a Point source row with none reads its distance group. */
type DistanceGroup = Pick<TableRow, 'has' | 'number' | 'text'>;

/** A Point source row that reads its distance group from another table
 *  (`placement.with_distance_group` of the export). */
class FilledDistanceRow extends TableRow {
	constructor(
		ps: TableRow,
		private readonly group: DistanceGroup
	) {
		super(ps.slug, ps.table, ps.container, ps.row);
	}

	override has(name: string): boolean {
		return DISTANCE_GROUP.has(name) ? this.group.has(name) : super.has(name);
	}

	override number(name: string): number | null {
		return DISTANCE_GROUP.has(name) ? this.group.number(name) : super.number(name);
	}

	override text(name: string): string | null {
		return DISTANCE_GROUP.has(name) ? this.group.text(name) : super.text(name);
	}
}

/** The distance group of an X-ray binary row (`placement.xray_distances`):
 *  its adopted distance with the 1σ bounds, none with no error, its method
 *  and the row's source. */
function xRayDistanceGroup(binary: TableRow, distance: number): DistanceGroup {
	const error = binary.number('adopted_distance_error');
	const numbers: Record<string, number | null> = {
		distance,
		distance_lower: error === null ? null : distance - error,
		distance_upper: error === null ? null : distance + error
	};
	const texts: Record<string, string | null> = {
		distance_method: binary.text('adopted_method'),
		distance_source: binary.text('x_ray_binary_source')
	};
	return {
		has: () => true,
		number: (name) => numbers[name] ?? null,
		text: (name) => texts[name] ?? null
	};
}

/** The rows of a record, as the render tree places them. A Point source row
 *  with no distance group reads that of its Pulsar timing row, else the
 *  adopted distance of its X-ray binary row. The served Point source tiles
 *  keep the null group. */
export function withDistanceGroup(rows: Map<string, TableRow>): Map<string, TableRow> {
	const ps = rows.get(POINT_SOURCE_SLUG);
	if (!ps || ps.number('distance') !== null) return rows;
	const timing = rows.get(PULSAR_TIMING_SLUG);
	const binary = rows.get(X_RAY_BINARY_SLUG);
	const adopted = binary?.number('adopted_distance') ?? null;
	if (timing && timing.number('distance') !== null) {
		rows.set(POINT_SOURCE_SLUG, new FilledDistanceRow(ps, timing));
	} else if (binary && adopted !== null) {
		rows.set(POINT_SOURCE_SLUG, new FilledDistanceRow(ps, xRayDistanceGroup(binary, adopted)));
	}
	return rows;
}

export interface ExtrasolarRecord {
	id: number;
	metadata: MetadataRow;
	/** Rows by table slug: the home table's, and those the mask names. */
	rows: ReadonlyMap<string, TableRow>;
	/** Slug of the home table. */
	home: string | null;
	/** The export's credits for its catalogues. */
	credits: readonly ExtrasolarCredit[];
}

/** Why an ID has no page. */
export type MissingReason =
	/** The host serves no extrasolar export. */
	| 'unconfigured'
	/** Not an ID of this export. */
	| 'id'
	/** The host may not show the Metadata table. */
	| 'barred'
	/** Never minted, or retired. */
	| 'no-row'
	/** A file of it is absent or does not decode. Only `many` answers this. */
	| 'unreadable';

export type ExtrasolarLookupResult =
	| { kind: 'live'; record: ExtrasolarRecord }
	| { kind: 'alias'; id: number; target: number }
	| { kind: 'missing'; reason: MissingReason };

export interface LookupOptions {
	/** False: only the Metadata row, which is all that a page title needs. */
	data?: boolean;
}

/** Where the lookup reads the export. */
export interface LookupSource {
	metadata(): Promise<ExtrasolarMetadata | null>;
	/** A file, decoded, its header token checked against `token`. */
	file(path: string, token: string): Promise<Container>;
	allowed(entry: { distribution?: string }): boolean;
}

export interface LookupLimits {
	tiles: number;
	results: number;
}

const DEFAULT_LIMITS: LookupLimits = { tiles: 32, results: 64 };
/** The lookups that `many` runs at once. Their tiles stay under the tile LRU. */
export const MANY_IN_FLIGHT = 8;

/** A parallax under this many times its error gives no distance. */
const MIN_PARALLAX_SNR = 5;
/** A Gaia DR4 row over this RUWE has a suspect parallax: the data pipeline's
 *  interim cut, `gaia.MAX_RUWE`, until a DR4 fidelity catalogue. */
const MAX_RUWE = 1.4;
/** The source of the values that the literature table gives. */
export const LITERATURE = 'literature';
/** The source of a paper's estimate from an empirical relation: not a measurement. */
export const RELATION = 'literature-relation';
/** The source of the values of a star's system, as its tree and its shared distance. */
export const STAR_SYSTEMS = 'star-systems';
/** The `distance_method` of a distance that a measured parallax gives. */
const MEASURED_PARALLAX = 'parallax';
/** How many times more precise than a Gaia parallax a group must be to win. */
const GAIA_MARGIN = 2;
/** SIMBAD's parallax, which on a row with its own is Gaia DR2's. */
const SIMBAD_PARALLAX = 'simbad-parallax';
/** The catalogues of X-ray binaries. Each gives a distance of its own, and the
 *  System row of a held star of one names them in its `sources`. */
export const X_RAY_BINARY_SOURCES: ReadonlySet<string> = new Set([
	'fortin-lmxb',
	'fortin-hmxb',
	'watchdog',
	'blackcat',
	'xrb-papers'
]);

/** The catalogues of the compact objects. Their parallaxes are their objects'
 *  own, so GAIA_MARGIN does not apply to them. */
const COMPACT_SOURCES: ReadonlySet<string> = new Set([
	'atnf-psrcat',
	'mcgill-magnetars',
	'fast-gpps',
	...X_RAY_BINARY_SOURCES
]);
/** The `distance_method` of the distance of a globular cluster. */
const CLUSTER = 'cluster';

/** The Gaia astrometry source, which the cut and GAIA_MARGIN apply to. */
const GAIA_ASTROMETRY = 'gaia-dr4';

export const BINARY_ORBIT_SLUG = 'binary-orbit';
/** Gaia DR4 orbit solutions that fit the light centre's motion on the sky,
 *  with a parallax of their own. The same set as the data pipeline's
 *  `gaia_orbits.ASTROMETRIC`. */
const ASTROMETRIC_SOLUTIONS = new Set([
	'AstroSpectroSB2',
	'AstroSpectroSB1',
	'Orbital',
	'VIMO',
	'OrbitalAlternative'
]);

/** The parallax that gives a star its distance, mas. */
export interface DistanceParallax {
	parallax: number;
	error: number;
	/** True when it is the parallax of the star's orbit solution. */
	fromOrbit: boolean;
}

/** The table-2 row of a record whose orbit solution is astrometric. */
export function astrometricOrbit(record: ExtrasolarRecord): TableRow | null {
	const orbit = record.rows.get(BINARY_ORBIT_SLUG);
	const type = orbit?.text('nss_solution_type');
	return orbit && type && ASTROMETRIC_SOLUTIONS.has(type) ? orbit : null;
}

/** The parallax of an orbit solution, where it is over 5 times its error. */
function orbitParallax(orbit: TableRow | null): DistanceParallax | null {
	const parallax = orbit?.number('parallax_nss') ?? null;
	const error = orbit?.number('parallax_nss_error') ?? null;
	if (parallax === null || error === null || !(parallax / error > MIN_PARALLAX_SNR)) return null;
	return { parallax, error, fromOrbit: true };
}

/**
 * The parallax of the row, where it is over 5 times its error, with the
 * parallax of the astrometric orbit solution in its place where that is also
 * over 5 times its error. `orbit` is the record's `astrometricOrbit`. It has
 * no default, so that no caller gets the single-star parallax by omission.
 */
export function distanceParallax(row: TableRow, orbit: TableRow | null): DistanceParallax | null {
	const parallax = row.number('parallax');
	const error = row.number('parallax_error');
	if (parallax === null || error === null || !(parallax / error > MIN_PARALLAX_SNR)) return null;
	return orbitParallax(orbit) ?? { parallax, error, fromOrbit: false };
}

/** A star's distance in pc and the bounds of its uncertainty. */
export interface StarDistance {
	pc: number;
	lower: number | null;
	upper: number | null;
	lowerPercentile: number | null;
	upperPercentile: number | null;
	/** `suspect parallax`: a 5σ Gaia parallax that fails the cut against
	 *  spurious stars. `catalogue`: a planet host's distance in its exoplanet
	 *  catalogue. */
	from: 'parallax' | 'suspect parallax' | 'group' | 'catalogue';
	/** The catalogue of a distance from the distance group or of a planet host. */
	source: string | null;
	/** The parallax that gives the distance, where one does. */
	parallax: DistanceParallax | null;
}

function fromParallax(used: DistanceParallax, from: StarDistance['from']): StarDistance {
	const { parallax, error } = used;
	return {
		pc: 1000 / parallax,
		lower: 1000 / (parallax + error),
		upper: 1000 / (parallax - error),
		lowerPercentile: null,
		upperPercentile: null,
		from,
		source: null,
		parallax: used
	};
}

/**
 * The distance of a star by the rule of the render tree
 * (`docs/export-format/extrasolar.md`): a distance from a paper, the shared
 * distance of its star system, a 5σ parallax that is not flagged and that no
 * more precise measured parallax in the group beats, the distance group, a
 * planet host's catalogue distance, then a flagged 5σ parallax. A row is
 * flagged when its Gaia astrometry is marked unreliable or has a RUWE over
 * MAX_RUWE (the pipeline's `gaia.dr4_quality`). A flagged row has
 * a distance only from a paper or its system, or when Hipparcos, SIMBAD, an
 * exoplanet catalogue, a white-dwarf spectrum or an X-ray binary's distance saw
 * it, as `placement.seen` decides. `orbit` is the record's `astrometricOrbit`,
 * whose 5σ parallax stands for the row's.
 */
export function starDistance(row: TableRow, orbit: TableRow | null): StarDistance | null {
	const group = groupDistance(row);
	// A paper's distance is chosen on purpose. Parallax noise puts the stars of a
	// system further apart in depth than the system is wide.
	if (group?.source === LITERATURE || group?.source === STAR_SYSTEMS) return group;
	const ruwe = row.number('ruwe');
	const flagged =
		row.text('astrometry_source') === GAIA_ASTROMETRY &&
		(row.flag('unreliable_astrometry') === true || (ruwe !== null && ruwe > MAX_RUWE));
	const used = distanceParallax(row, orbit);
	if (used && !flagged && !(group && betterThanParallax(row, group))) {
		return fromParallax(used, 'parallax');
	}
	const seen =
		!flagged ||
		group?.source === 'magellanic-clouds' ||
		row.text('hipparcos_photometry_source') !== null ||
		row.text('simbad_photometry_source') !== null ||
		row.text('host_star_source') !== null ||
		row.text('white_dwarf_spectrum_source') !== null ||
		X_RAY_BINARY_SOURCES.has(row.text('distance_source') ?? '');
	if (!seen) return null;
	return group ?? hostDistance(row, orbit) ?? (used && fromParallax(used, 'suspect parallax'));
}

/** Whether the group outranks the row's parallax, as the export's
 *  `placement` decides. The distance of an X-ray binary's globular cluster
 *  does: the ingest keeps it only when the point's parallax agrees with the
 *  cluster's mean parallax. Else a
 *  measured parallax must be more precise. Against Gaia astrometry, the
 *  distance catalogues must be twice as precise, because they copy Gaia's
 *  parallax with its error rounded down. A pulsar's or an X-ray binary's own
 *  parallax competes with no margin. SIMBAD's parallax and a distance from a
 *  prior or from a group of stars stay below the star's parallax. The
 *  single-star values decide, as for the 5σ test. */
function betterThanParallax(row: TableRow, group: StarDistance): boolean {
	const method = row.text('distance_method');
	const source = group.source ?? '';
	if (X_RAY_BINARY_SOURCES.has(source) && method === CLUSTER) return true;
	const parallax = row.number('parallax');
	const error = row.number('parallax_error');
	if (group.lower === null || group.upper === null || parallax === null || error === null) {
		return false;
	}
	const spread = (group.upper - group.lower) / (2 * group.pc);
	if (method !== MEASURED_PARALLAX || source === SIMBAD_PARALLAX) return false;
	const gaia = row.text('astrometry_source') === GAIA_ASTROMETRY;
	const margin = gaia && !COMPACT_SOURCES.has(source) ? GAIA_MARGIN : 1;
	return margin * spread < error / parallax;
}

function groupDistance(row: TableRow): StarDistance | null {
	const distance = row.number('distance');
	if (distance === null || distance <= 0) return null;
	return {
		pc: distance,
		lower: row.number('distance_lower'),
		upper: row.number('distance_upper'),
		lowerPercentile: row.number('distance_lower_percentile'),
		upperPercentile: row.number('distance_upper_percentile'),
		from: 'group',
		source: row.text('distance_source'),
		parallax: null
	};
}

/** A planet host's distance in its exoplanet catalogue. A 5σ orbit parallax
 *  measures it better. */
function hostDistance(row: TableRow, orbit: TableRow | null): StarDistance | null {
	const pc = row.number('host_distance');
	if (pc === null || pc <= 0) return null;
	const fromOrbit = orbitParallax(orbit);
	if (fromOrbit) return fromParallax(fromOrbit, 'parallax');
	const error = row.number('host_distance_error');
	return {
		pc,
		lower: error === null || error >= pc ? null : pc - error,
		upper: error === null ? null : pc + error,
		lowerPercentile: null,
		upperPercentile: null,
		from: 'catalogue',
		source: row.text('host_star_source'),
		parallax: null
	};
}

/** The home row of a record, where it has one. */
export function homeRow(record: ExtrasolarRecord): TableRow | null {
	return (record.home && record.rows.get(record.home)) || null;
}

export const POINT_SOURCE_SLUG = 'point-source';
export const SYSTEM_SLUG = 'system';
/** The home table of a galaxy. */
export const REDSHIFT_SLUG = 'redshift';
/** The home table of a star cluster. */
export const POPULATION_SLUG = 'population';
/** The home table of a group, a cluster or a supercluster of galaxies. */
export const GALAXY_GROUP_SLUG = 'galaxy-group';
/** The home table of a pulsar or a magnetar that no other catalogue holds. */
export const PULSAR_TIMING_SLUG = 'pulsar-timing';
/** The table of the white-dwarf fits of stored stars. */
export const WHITE_DWARF_FIT_SLUG = 'white-dwarf-fit';
/** The table of the X-ray binaries, on the row of the binary's point or root. */
export const X_RAY_BINARY_SLUG = 'x-ray-binary';
/** The home table of the central black hole of a galaxy. */
export const BLACK_HOLE_MASS_SLUG = 'black-hole-mass';
/** The table of the ULX candidates: the home of a candidate, and a row of an
 *  X-ray binary that is one. */
export const ULX_SLUG = 'ulx';

/** The home tables of a galaxy, a star cluster and a group of galaxies. */
const PLACE_HOMES = new Set([REDSHIFT_SLUG, POPULATION_SLUG, GALAXY_GROUP_SLUG]);

/** A galaxy's catalogue radius and a group's extent have no visible limb. */
export function hasCentredLabel(record: ExtrasolarRecord): boolean {
	return record.home === GALAXY_GROUP_SLUG || record.home === REDSHIFT_SLUG;
}

/** A galaxy, a star cluster or a group of galaxies. */
export function isPlace(record: ExtrasolarRecord): boolean {
	return record.home !== null && PLACE_HOMES.has(record.home);
}

/** The place whose members draw with a focused object, as the stars of a
 *  system draw with a focused star: a place that lists members, else the place
 *  that holds the object, such as the cluster of a star. Null for none. */
export function placeRoot(record: ExtrasolarRecord): number | null {
	if (isPlace(record) && memberIds(record).length > 0) return record.id;
	return record.metadata.parent;
}

/** The IDs of the members that the home row lists, in its order;
 *  empty for a home table with no `members` list. */
export function memberIds(record: ExtrasolarRecord): number[] {
	const home = homeRow(record);
	if (!home?.has('members')) return [];
	const span = home.container.list('members').items(home.row);
	if (!span) return [];
	return Array.from(home.container.ids('members.item').subarray(span[0], span[1]));
}

/** The home table of a nebula. */
export const EXTENDED_SLUG = 'extended';

/** The ID of the primary point of a star system node. A point that holds
 *  several stars is its own primary. Null for an ID that is not a node. */
export function systemPrimary(record: ExtrasolarRecord): number | null {
	return record.rows.get(SYSTEM_SLUG)?.number('primary') ?? null;
}

/** The home tables whose objects are at their adopted distance: a nebula
 *  (`nebulae.ts`), the central black hole of a galaxy and a ULX candidate. */
export const ADOPTED_HOMES: ReadonlySet<string> = new Set([
	EXTENDED_SLUG,
	BLACK_HOLE_MASS_SLUG,
	ULX_SLUG
]);

/** Whether the record places the object in 3D. */
export function hasDistance(record: ExtrasolarRecord): boolean {
	const home = homeRow(record);
	if (ADOPTED_HOMES.has(record.home ?? '')) return home?.number('adopted_distance') != null;
	return home !== null && starDistance(home, astrometricOrbit(record)) !== null;
}

export function readMetadataRow(c: Container, row: number): MetadataRow {
	const alias = c.isValid('alias_target', row) ? c.ids('alias_target')[row] : 0;
	return {
		id: c.ids('id')[row],
		name: c.strings('name').get(row),
		nameSource: c.dict('name_source').get(row),
		class: c.dict('class').get(row),
		classSource: c.dict('class_source').get(row),
		crossIds: c.crossIds('cross_ids').get(row) ?? [],
		mask: c.uint32('mask')[row],
		system: c.isValid('system', row) ? c.ids('system')[row] : null,
		parent: c.has('parent') && c.isValid('parent', row) ? c.ids('parent')[row] : null,
		families: c.has('families') ? c.uint64('families')[row] : 0n,
		familiesEstimated: c.has('families_estimated') ? c.uint64('families_estimated')[row] : 0n,
		compactFamilies: c.has('compact_families') ? c.uint64('compact_families')[row] : 0n,
		compactFamiliesEstimated: c.has('compact_families_estimated')
			? c.uint64('compact_families_estimated')[row]
			: 0n,
		galaxyFamilies: c.has('galaxy_families') ? c.uint64('galaxy_families')[row] : 0n,
		galaxyFamiliesEstimated: c.has('galaxy_families_estimated')
			? c.uint64('galaxy_families_estimated')[row]
			: 0n,
		spectralType: c.strings('spectral_type').get(row),
		radius: c.isValid('radius', row)
			? {
					solar: c.float32('radius')[row],
					source: c.dict('radius_source').get(row) as StarRadiusSource
				}
			: null,
		object: c.has('object') && c.isValid('object', row) && c.bool('object')[row] === 1,
		aliasTarget: alias > 0 ? alias : null
	};
}

interface NumberedTable {
	slug: string;
	table: ExtrasolarTable;
}

export class ExtrasolarLookup {
	private readonly splits = new Map<string, Promise<SplitTree>>();
	private readonly tiles: LruPromiseCache<Container>;
	private readonly results: LruPromiseCache<ExtrasolarLookupResult>;

	constructor(
		private readonly source: LookupSource,
		limits: LookupLimits = DEFAULT_LIMITS
	) {
		this.tiles = new LruPromiseCache(limits.tiles);
		this.results = new LruPromiseCache(limits.results);
	}

	/** The ID of the galaxy that holds the Sun in this lookup's export. Null
	 *  where it has none or names none. */
	async homeGalaxy(): Promise<number | null> {
		return (await this.source.metadata())?.home_galaxy ?? null;
	}

	/** The number of the table `slug` in this lookup's export, which an ID of
	 *  that home table holds (`tableOf`). Null where the export has no such
	 *  table. */
	async tableNumber(slug: string): Promise<number | null> {
		return (await this.source.metadata())?.tables[slug]?.number ?? null;
	}

	/** The records of the live ID that `id` names: its own, or its alias
	 *  target's. Chains are collapsed at export, so one hop is enough. */
	async live(id: string | number, options: LookupOptions = {}): Promise<ExtrasolarLookupResult> {
		const first = await this.lookup(id, options);
		return first.kind === 'alias' ? this.lookup(first.target, options) : first;
	}

	/** The records of an ID, from its URL text or as a number. Rejects when a
	 *  file does not load; a `missing` result is the export's answer. */
	lookup(id: string | number, options: LookupOptions = {}): Promise<ExtrasolarLookupResult> {
		const data = options.data ?? true;
		return this.results.getOrCompute(`${id}:${data}`, () => this.resolve(String(id), data));
	}

	/** The records of many IDs, in their order, `MANY_IN_FLIGHT` at a time. One
	 *  failure loses one ID only: it gives null where the next lookup may
	 *  succeed, and a `missing` result where it meets the same failure. */
	async many(
		ids: readonly number[],
		options: LookupOptions = {}
	): Promise<(ExtrasolarLookupResult | null)[]> {
		const out: (ExtrasolarLookupResult | null)[] = new Array(ids.length).fill(null);
		let next = 0;
		const worker = async () => {
			while (next < ids.length) {
				const k = next++;
				out[k] = await this.lookup(ids[k], options).catch(
					(e: unknown): ExtrasolarLookupResult | null => {
						console.warn(`[extrasolar] lookup of ${ids[k]} failed:`, e);
						return extrasolarPermanent(e) ? { kind: 'missing', reason: 'unreadable' } : null;
					}
				);
			}
		};
		await Promise.all(Array.from({ length: Math.min(MANY_IN_FLIGHT, ids.length) }, worker));
		return out;
	}

	private async resolve(text: string, data: boolean): Promise<ExtrasolarLookupResult> {
		const meta = await this.source.metadata();
		if (!meta) return { kind: 'missing', reason: 'unconfigured' };
		const numbered = new Map<number, NumberedTable>();
		for (const [slug, table] of Object.entries(meta.tables)) {
			if (table.number !== null) numbered.set(table.number, { slug, table });
		}
		const id = parseExtrasolarId(text, new Set(numbered.keys()));
		if (id === null) return { kind: 'missing', reason: 'id' };
		const metaTable = meta.tables[METADATA_SLUG];
		if (!metaTable || !this.source.allowed(metaTable)) return { kind: 'missing', reason: 'barred' };

		const cell = cellOf(id);
		const home = numbered.get(tableOf(id))!;
		const homeShown = data && this.source.allowed(home.table);
		const [metaTile, homeTile] = await Promise.all([
			this.tile(METADATA_SLUG, metaTable, cell),
			homeShown ? this.tile(home.slug, home.table, cell) : null
		]);
		const metaRow = findId(metaTile.ids('id'), id);
		if (metaRow < 0) return { kind: 'missing', reason: 'no-row' };
		const metadata = readMetadataRow(metaTile, metaRow);
		if (metadata.aliasTarget !== null) {
			return { kind: 'alias', id, target: metadata.aliasTarget };
		}

		const rows = new Map<string, TableRow>();
		const adopt = (entry: NumberedTable, tile: Container) => {
			const row = findId(tile.ids('id'), id);
			if (row >= 0) rows.set(entry.slug, new TableRow(entry.slug, entry.table, tile, row));
		};
		if (homeTile) adopt(home, homeTile);
		if (data) {
			const others: NumberedTable[] = [];
			for (let n = FIRST_TABLE; n <= LAST_TABLE; n++) {
				const entry = numbered.get(n);
				if (!((metadata.mask >>> n) & 1) || !entry || entry === home) continue;
				if (this.source.allowed(entry.table)) others.push(entry);
			}
			const tiles = await Promise.all(
				others.map((entry) => this.tile(entry.slug, entry.table, cell))
			);
			others.forEach((entry, i) => adopt(entry, tiles[i]));
		}
		return {
			kind: 'live',
			record: {
				id,
				metadata,
				rows: withDistanceGroup(rows),
				home: home.slug,
				credits: meta.credits
			}
		};
	}

	/**
	 * The row of `id` in a table that no mask bit names, such as Interior.
	 * Null where the export has no such table, the host may not show it, or
	 * the table has no row for the ID.
	 */
	async row(slug: string, id: number): Promise<TableRow | null> {
		const meta = await this.source.metadata();
		const table = meta?.tables[slug];
		if (!table || !this.source.allowed(table)) return null;
		const tile = await this.tile(slug, table, cellOf(id));
		const row = findId(tile.ids('id'), id);
		return row < 0 ? null : new TableRow(slug, table, tile, row);
	}

	private split(slug: string, table: ExtrasolarTable): Promise<SplitTree> {
		const key = `${slug}?v=${table.token}`;
		const held = this.splits.get(key);
		if (held) return held;
		const p = this.source
			.file(table.split, table.token)
			.then((c) => SplitTree.fromBits(c.bits('split')));
		this.splits.set(key, p);
		p.catch(() => {
			if (this.splits.get(key) === p) this.splits.delete(key);
		});
		return p;
	}

	private async tile(slug: string, table: ExtrasolarTable, cell: number): Promise<Container> {
		const split = await this.split(slug, table);
		const path = extrasolarPath(table.tile, split.tileOf(cell));
		return this.tiles.getOrCompute(`${path}?v=${table.token}`, () =>
			this.source.file(path, table.token)
		);
	}
}

/** The page's lookup, over the host's extrasolar URL. A file from another
 *  export than `metadata.json` prompts the reload on its own. */
export const extrasolarLookup = new ExtrasolarLookup({
	metadata: fetchExtrasolarMetadata,
	file: (path, token) => fetchExtrasolarFile(path, token),
	allowed: extrasolarAllowed
});
