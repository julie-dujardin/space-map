/**
 * A nebula of the extrasolar catalogue (`docs/export-format/extrasolar.md`,
 * "Extended (table 10)"), and the header of its 3D shape ("Shapes").
 */

import { cloudDepth, type CloudDepth } from './magellanic';
import { gunzip } from '#lib/fetch/gz.ts';
import { fetchWithTimeout } from '#lib/fetch/fetch-timeout.ts';
import {
	ExtrasolarStatusError,
	checkExtrasolarToken,
	extrasolarAllowed,
	extrasolarPath,
	extrasolarUrl,
	fetchExtrasolarMetadata,
	type ExtrasolarShapes
} from './files';
import { EXTENDED_SLUG, extrasolarLookup, type ExtrasolarRecord, type TableRow } from './lookup';
import { citations, type SystemCitation } from './systems';

export function isNebula(record: ExtrasolarRecord): boolean {
	return record.home === EXTENDED_SLUG;
}

/** A distance with its error and how it was had. */
export interface NebulaDistance {
	depth?: CloudDepth;
	pc: number;
	errorPc: number | null;
	method: string | null;
	/** The source marks it of low accuracy. */
	lowAccuracy: boolean;
}

/** A value of a catalogue, and the papers that the catalogue cites for it. */
export interface Cited<T> {
	value: T;
	/** A key of the `*_source` columns: the catalogue. */
	source: string | null;
	/** Bibcodes, or the catalogue's own words for the papers, joined by `;`;
	 *  null where it cites none. */
	reference: string | null;
}

/** The Extended row of a nebula, by column group. A group with no value is null. */
export interface NebulaRow {
	ra: number | null;
	dec: number | null;
	/** Arcsec on the sky: the axes, else a radius as both. */
	axes: Cited<{ major: number; minor: number | null; radius: boolean }> | null;
	/** Deg on the sky, from the area where the catalogue gives no axes. */
	areaDeg2: Cited<number> | null;
	positionAngle: Cited<number> | null;
	/** The distance the scene places it at. Its source and reference are what
	 *  gave it: the catalogue and paper of its own, its star's astrometry, or
	 *  its whole's; neither for its host's, which the host credits. */
	adopted: Cited<NebulaDistance> | null;
	/** Its own, from a distance catalogue. */
	own: Cited<NebulaDistance> | null;
	status: Cited<string> | null;
	morphology: Cited<string> | null;
	brightnessClass: Cited<string> | null;
	opacityClass: Cited<number> | null;
	peakExtinction: Cited<number> | null;
	flux1Ghz: Cited<{ jy: number; lowerLimit: boolean }> | null;
	localBubbleWall: Cited<boolean> | null;
	/** The linked objects, by ID. */
	centralStar: number | null;
	pulsar: number | null;
	illuminatingStar: number | null;
	ionisingCluster: number | null;
	parts: number[];
	/** Bit n is entry n of `nebula_families` in `metadata.json`. */
	families: bigint;
	shape: { file: string; kind: string; reference: string | null } | null;
	/** The works that the references name, by bibcode. A bibcode with none
	 *  names no work that the export knows. */
	citations: SystemCitation[];
}

function cited<T>(
	value: T | null,
	row: TableRow,
	source: string,
	reference?: string
): Cited<T> | null {
	if (value === null) return null;
	return {
		value,
		source: row.text(`${source}_source`),
		reference: reference ? row.text(reference) : null
	};
}

function ids(row: TableRow, name: string): number[] {
	if (!row.has(name)) return [];
	const span = row.container.list(name).items(row.row);
	if (!span) return [];
	const items = row.container.ids(`${name}.item`);
	return [...items.subarray(span[0], span[1])];
}

function axesOf(row: TableRow): NebulaRow['axes'] {
	const major = row.number('major_axis');
	const radius = row.number('radius');
	const value =
		major !== null
			? { major, minor: row.number('minor_axis'), radius: false }
			: radius !== null
				? { major: 2 * radius, minor: null, radius: true }
				: null;
	return cited(value, row, 'sky_shape', 'axes_reference');
}

/** The Extended row of a record; null for a record that is no nebula. */
export function nebulaRow(record: ExtrasolarRecord): NebulaRow | null {
	const row = record.rows.get(EXTENDED_SLUG);
	if (!row) return null;
	const adopted = row.number('adopted_distance');
	const own = row.number('distance');
	const shapeFile = row.text('shape_file');
	return {
		ra: row.number('ra'),
		dec: row.number('dec'),
		axes: axesOf(row),
		areaDeg2:
			row.number('major_axis') === null && row.number('radius') === null
				? cited(row.number('area'), row, 'sky_shape')
				: null,
		positionAngle: cited(
			row.number('position_angle'),
			row,
			'sky_shape',
			'position_angle_reference'
		),
		adopted:
			adopted === null
				? null
				: {
						value: {
							pc: adopted,
							errorPc: row.number('adopted_distance_error'),
							...(row.text('adopted_method') === 'surface' && {
								depth: cloudDepth(row, 'adopted_method') ?? undefined
							}),
							method: row.text('adopted_method'),
							lowAccuracy: row.flag('adopted_low_accuracy') === true
						},
						source: row.text('adopted_source'),
						reference: row.text('adopted_reference')
					},
		own: cited(
			own === null
				? null
				: {
						pc: own,
						errorPc: row.number('distance_error'),
						method: row.text('distance_method'),
						lowAccuracy: row.flag('distance_low_accuracy') === true
					},
			row,
			'distance',
			'distance_reference'
		),
		status: cited(row.text('status'), row, 'status'),
		morphology: cited(row.text('morphology'), row, 'morphology', 'morphology_reference'),
		brightnessClass: cited(row.text('brightness_class'), row, 'brightness_class'),
		opacityClass: cited(row.number('opacity_class'), row, 'opacity'),
		peakExtinction: cited(row.number('peak_extinction'), row, 'extinction'),
		flux1Ghz: cited(
			row.number('flux_1ghz') === null
				? null
				: { jy: row.number('flux_1ghz')!, lowerLimit: row.flag('flux_1ghz_lower_limit') === true },
			row,
			'radio'
		),
		localBubbleWall: cited(row.flag('local_bubble_wall'), row, 'local_bubble'),
		centralStar: row.number('central_star'),
		pulsar: row.number('pulsar'),
		illuminatingStar: row.number('illuminating_star'),
		ionisingCluster: row.number('ionising_cluster'),
		parts: ids(row, 'parts'),
		families: row.bigint('nebula_families') ?? 0n,
		shape: shapeFile
			? {
					file: shapeFile,
					kind: row.text('shape_kind') ?? '',
					reference: row.text('shape_reference')
				}
			: null,
		citations: citations(row, 'citations')
	};
}

/** The semi-axes of a nebula on the sky at its adopted distance, pc; null with no size. */
export function nebulaSemiAxesPc(row: NebulaRow): [number, number] | null {
	const pc = row.adopted?.value.pc;
	if (!pc) return null;
	const arcsec = (Math.PI / 180 / 3600) * pc;
	if (row.axes) {
		const { major, minor } = row.axes.value;
		return [(major / 2) * arcsec, ((minor ?? major) / 2) * arcsec];
	}
	if (row.areaDeg2) {
		const radius = Math.sqrt(row.areaDeg2.value / Math.PI) * 3600 * arcsec;
		return [radius, radius];
	}
	return null;
}

/** The Metadata names of `ids`, by ID. A name that does not load is left out. */
export async function linkedNames(ids: readonly number[]): Promise<Map<number, string>> {
	const found = await Promise.all(
		ids.map((id) => extrasolarLookup.live(id, { data: false }).catch(() => null))
	);
	const out = new Map<number, string>();
	found.forEach((result, i) => {
		const name = result?.kind === 'live' ? result.record.metadata.name : null;
		if (name) out.set(ids[i], name);
	});
	return out;
}

/** A paper behind a shape's light. */
export interface ShapeWork {
	short: string;
	citation: string;
	url: string | null;
}

/** A band of a shape: lines with one total flux, null where none is published.
 *  `follows` names the band whose shares it takes, where its source gives no
 *  geometry of its own; a total's `source` is the Extended catalogue that
 *  gives it, else `works` are the papers it rests on. */
export interface ShapeBand {
	id: string;
	lines: string[];
	total: {
		flux_cgs: number;
		observed: boolean;
		citation: string;
		source?: string;
		works?: ShapeWork[];
	} | null;
	follows?: string;
}

/** A detail file of a split shape: the octant it fills and the run of the
 *  coarse file it replaces, [start, count]. */
export interface ShapeRegion {
	region: number;
	file: string;
	coarse: [number, number];
}

/** What a shape file says of itself, as its header holds it. */
export interface ShapeHeader {
	kind: string;
	source: string;
	brightness: string | null;
	assumes: string[];
	lacks: string[];
	bands: ShapeBand[];
	/** The reddening its source states for its light, with its papers. */
	extinction?: { citation: string; works?: ShapeWork[] } | null;
	role: 'whole' | 'coarse' | 'detail';
	/** On a coarse file. */
	regions: ShapeRegion[];
	/** The sky axes are pc at this distance. */
	referenceDistancePc: number;
	depthScalesWithDistance: boolean;
	/** The shape's origin; null where it is the nebula's own place. */
	centreIcrsDeg: [number, number] | null;
	gaussians: number;
}

/** A shape file: its header and its Gaussians, pc about its origin on axes
 *  east, north and away. */
export interface ShapeFile {
	header: ShapeHeader;
	/** 3 per Gaussian. */
	centres: Float32Array;
	/** 6 per Gaussian: xx, xy, xz, yy, yz, zz. */
	covariances: Float32Array;
	/** One per band per Gaussian. */
	shares: Float32Array;
}

const NEBS = 'NEBS';
/** The layout this reader knows. */
const NEBS_VERSION = 1;
/** The header's JSON starts here, after its magic, version and length. */
const HEADER_AT = 12;

/** Read the header of a NEBS payload. */
export function shapeHeader(bytes: ArrayBuffer): ShapeHeader & { token: string } {
	const view = new DataView(bytes);
	const magic = new TextDecoder().decode(new Uint8Array(bytes, 0, 4));
	if (magic !== NEBS) throw new Error(`not a shape file: ${magic}`);
	const version = view.getUint16(4, true);
	if (version !== NEBS_VERSION) throw new Error(`shape file of version ${version}`);
	const length = view.getUint32(8, true);
	const header = JSON.parse(new TextDecoder().decode(new Uint8Array(bytes, HEADER_AT, length))) as {
		token: string;
		kind: string;
		source: string;
		brightness?: string | null;
		assumes?: string[];
		lacks?: string[];
		bands: ShapeBand[];
		extinction?: ShapeHeader['extinction'];
		role: ShapeHeader['role'];
		regions?: ShapeRegion[];
		reference_distance_pc: number;
		depth_scales_with_distance: boolean;
		centre: { icrs_deg: [number, number] | null };
		gaussians: number;
	};
	return {
		token: header.token,
		kind: header.kind,
		source: header.source,
		brightness: header.brightness ?? null,
		assumes: header.assumes ?? [],
		lacks: header.lacks ?? [],
		bands: header.bands,
		extinction: header.extinction ?? null,
		role: header.role,
		regions: header.regions ?? [],
		referenceDistancePc: header.reference_distance_pc,
		depthScalesWithDistance: header.depth_scales_with_distance,
		centreIcrsDeg: header.centre.icrs_deg,
		gaussians: header.gaussians
	};
}

/** Read a whole NEBS payload. */
export function decodeShape(bytes: ArrayBuffer): ShapeFile & { header: { token: string } } {
	const header = shapeHeader(bytes);
	const n = header.gaussians;
	const b = header.bands.length;
	const start = HEADER_AT + new DataView(bytes).getUint32(8, true);
	if (bytes.byteLength !== start + 4 * n * (9 + b)) {
		throw new Error(`shape file: ${bytes.byteLength} bytes for ${n} Gaussians`);
	}
	return {
		header,
		centres: new Float32Array(bytes, start, 3 * n),
		covariances: new Float32Array(bytes, start + 12 * n, 6 * n),
		shares: new Float32Array(bytes, start + 36 * n, b * n)
	};
}

/** Where the export serves its shapes, and whether this host may show them;
 *  null where it may not or there are none. */
async function shapeSection() {
	const meta = await fetchExtrasolarMetadata();
	const shapes = meta?.shapes;
	return shapes && extrasolarAllowed(shapes) ? shapes : null;
}

/** A shape's header, and the export's lines that light it. */
export interface ShapeInfo {
	header: ShapeHeader;
	lines: NonNullable<ExtrasolarShapes['lines']>;
}

/** The header of a nebula's 3D shape file. Null where the export has no shapes
 *  or the host may not show them. */
export async function fetchShapeHeader(file: string): Promise<ShapeInfo | null> {
	const shapes = await shapeSection();
	if (!shapes) return null;
	const path = extrasolarPath(shapes.path, { file });
	const url = extrasolarUrl(path, shapes.token);
	const res = await fetchWithTimeout(url, { priority: 'low' });
	if (!res.ok) throw new ExtrasolarStatusError(url, res.status);
	const header = shapeHeader(await headerBytes(res));
	checkExtrasolarToken(path, header.token, shapes.token);
	return { header, lines: shapes.lines ?? {} };
}

/** A whole shape file, token checked. Null where the export has no shapes or
 *  the host may not show them. */
export async function fetchShape(file: string, signal?: AbortSignal): Promise<ShapeFile | null> {
	const shapes = await shapeSection();
	if (!shapes) return null;
	const path = extrasolarPath(shapes.path, { file });
	const url = extrasolarUrl(path, shapes.token);
	const res = await fetchWithTimeout(url, { signal, priority: 'low' });
	if (!res.ok) throw new ExtrasolarStatusError(url, res.status);
	const shape = decodeShape(await gunzip(res).arrayBuffer());
	checkExtrasolarToken(path, shape.header.token, shapes.token);
	return shape;
}

/** The decoded bytes up to the end of a shape file's header; the rest of the
 *  file is not read. */
async function headerBytes(res: Response): Promise<ArrayBuffer> {
	const reader = gunzip(res).body!.getReader();
	let bytes = new Uint8Array(0);
	let need = HEADER_AT;
	try {
		while (bytes.length < need) {
			const { done, value } = await reader.read();
			if (done) break;
			const joined = new Uint8Array(bytes.length + value.length);
			joined.set(bytes);
			joined.set(value, bytes.length);
			bytes = joined;
			if (need === HEADER_AT && bytes.length >= HEADER_AT) {
				need += new DataView(bytes.buffer).getUint32(8, true);
			}
		}
	} finally {
		reader.cancel().catch(() => {});
	}
	return bytes.buffer;
}
