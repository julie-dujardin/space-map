/**
 * Files of the extrasolar export (`docs/export-format/extrasolar.md`), from
 * the host's own base URL. They are `metadata.json`, the record tiles, the
 * split tables, the render nodes and the ID files.
 *
 * Each file is fetched as `{base}/v1/x/{path}?v={token}`, and its header
 * repeats the token. A header token that is not the one in `metadata.json`
 * comes from another export. The fetch then fails, and the stale listeners
 * hear of it once, so the page can prompt a reload.
 */

import type { ExtrasolarSkyCultures } from './skycultures';
import { textureAllowed } from '#lib/host.ts';
import { gunzip, gunzipJson } from '#lib/fetch/gz.ts';
import { tilesBase } from '#lib/fetch/data-base.ts';
import { fetchWithTimeout } from '#lib/fetch/fetch-timeout.ts';
import { Container, ContainerFormatError, type ColumnType } from './container';

export const EXTRASOLAR_FORMAT = 1;

export interface ExtrasolarColumn {
	name: string;
	type: ColumnType;
}

/** One record table. Its split table cuts it into HEALPix pixels. */
export interface ExtrasolarTable {
	/** Table number of the ID scheme; null for Metadata, which never mints. */
	number: number | null;
	token: string;
	/** Path of the split table. */
	split: string;
	/** Path pattern of a tile, with `{level}` and `{pixel}`. */
	tile: string;
	max_rows: number;
	rows: number;
	tiles: number;
	columns: ExtrasolarColumn[];
	distribution?: string;
}

/** The render trees: the Milky Way's stars and star clusters, and the galaxies
 *  with the star clusters of other galaxies. */
export const MILKY_WAY_TREE = 'mw';
export const GALAXY_TREE = 'gx';

/** One render tree, an octree of nodes cut by visibility range. */
export interface ExtrasolarTree {
	token: string;
	/** Path of the root node. */
	root: string;
	/** Path patterns of a node and of its ID file, with `{name}`. */
	node: string;
	ids: string;
	/** Centre and half size of the root box, in `units`. */
	centre: [number, number, number];
	half_size: number;
	/** Where a row's offsets start: `centre` of its node (also when absent), or
	 *  `nearest-to-origin`, the point of the node's box nearest the barycentre. */
	offsets?: string;
	/** Rows a full node holds. */
	node_rows: number;
	/** Apparent magnitude the stored visibility ranges are for. */
	range_limit_mag: number;
	units: string;
	frame: string;
	classes: Record<string, number>;
	nodes: number;
	depth: number;
	rows: number;
	columns: ExtrasolarColumn[];
	id_columns: ExtrasolarColumn[];
	distribution?: string;
	/** Path pattern of a node's shape file; in `gx` only. */
	shape?: string;
	shape_columns?: ExtrasolarColumn[];
	/** The angle (rad) a galaxy's half-light diameter spans at its shape range. */
	shape_pixel?: number;
	/** The galaxies' images; in `gx` only, absent without images. */
	image?: GalaxyImages;
}

/** The galaxies' images: their tree's directory under `v1`, the path
 *  patterns (with `{id}`) of a galaxy's card and its full map, and their
 *  token. By galaxy ID, the tier of each galaxy's images that are not open,
 *  the texel (arcsec) of each finest image coarser than 0.6″, and the view
 *  table (millimag) of each card with dust (`galaxyViewTexture`).
 *  `distribution` is the strictest tier of all. */
export interface GalaxyImages {
	tree: string;
	card: string;
	map: string;
	/** The galaxy page's survey picture. Absent from exports before it (2026-12). */
	hero?: string;
	token: string;
	distribution: string;
	/** Absent from exports that published before them (2026-12). */
	tiers?: Record<string, string>;
	texels?: Record<string, number>;
	dust?: Record<string, number[][]>;
}

/** What a credit is: a data set, which the scene credits while its objects
 *  draw, or a work that is not one, which /credits cites. */
export type CreditKind = 'catalogue' | 'paper';

export interface ExtrasolarCredit {
	/** A nebula catalogue's value in the `*_source` columns of Extended. */
	key?: string;
	name: string;
	kind: CreditKind;
	organisation: string;
	source: string;
	license?: string;
	attribution?: string;
	citation?: string;
	authors?: string[];
	/** In the credits of `metadata.json`: the kinds of object that it serves,
	 *  as the keys of the census (`objects`). */
	objects?: string[];
	/** In the credits of sky cultures: this places the deep-sky stand-ins. */
	deep_sky?: boolean;
}

/** The credit of the literature table, by the page of its source. */
export const LITERATURE_PAGE = '/constants/stars/literature.py';

/** Wikidata is credited on its own, as the source of the object metadata. */
export function isWikidataCredit(credit: ExtrasolarCredit): boolean {
	return credit.source === 'https://www.wikidata.org/';
}

/** The page of the stellar models that the Interior table is fitted to. */
export const MIST_PAGE = '//mist.science/';

/** The scene draws no interior, so the credit of the models is not its own. */
export function isInteriorCredit(credit: ExtrasolarCredit): boolean {
	return credit.source.includes(MIST_PAGE);
}

/** The kinds of the census that are credited under "Galaxies": the galaxies,
 *  and the groups, clusters and superclusters of galaxies. */
const GALAXY_KINDS: ReadonlySet<string> = new Set(['galaxy', 'galaxy_group']);

/** A credit that serves galaxies or their groups: listed under "Galaxies". */
export function isGalaxyCredit(credit: ExtrasolarCredit): boolean {
	return credit.objects?.some((kind) => GALAXY_KINDS.has(kind)) ?? false;
}

/** A credit listed under "Stars": it serves a kind that is not of the
 *  galaxies, star clusters included, or it names no kind. A credit of both
 *  is listed under each. */
export function isStarCredit(credit: ExtrasolarCredit): boolean {
	return !credit.objects?.length || credit.objects.some((kind) => !GALAXY_KINDS.has(kind));
}

/** The bar and popover: papers would crowd out the credits we owe. */
export function inSceneCredits(credit: ExtrasolarCredit): boolean {
	return credit.kind === 'catalogue' && !isWikidataCredit(credit) && !isInteriorCredit(credit);
}

/** The planet files: the index and one file per planetary system. */
export interface ExtrasolarPlanets {
	token: string;
	/** Path of the planet index. */
	index: string;
	/** Path pattern of a system file, with `{key}`. */
	system: string;
	systems: number;
	hosts: number;
	planets: number;
	/** The planet families of the planet records. */
	families: ExtrasolarFamily[];
	distribution?: string;
}

/** A star, compact-object or galaxy family of the Metadata masks, or a
 *  nebula family of the Extended masks, where entry n of `families`,
 *  `compact_families`, `galaxy_families` or `nebula_families` is bit n of its
 *  mask; or a planet family of the planet records. */
export interface ExtrasolarFamily {
	slug: string;
	wikidata: string[];
	/** The families that contain this one; empty on the root. */
	parents?: string[];
	published: number;
	estimated: number;
	/** Galaxy families only: false for a row kind, which has no page. */
	page?: boolean;
}

export interface ExtrasolarMetadata {
	format: number;
	exported: string;
	registry: { ingest: number; host: string };
	tables: Record<string, ExtrasolarTable>;
	trees: Record<string, ExtrasolarTree>;
	credits: ExtrasolarCredit[];
	families?: ExtrasolarFamily[];
	compact_families?: ExtrasolarFamily[];
	/** Absent in an export from before the galaxy families. */
	galaxy_families?: ExtrasolarFamily[];
	/** Absent in an export from before the nebula families. */
	nebula_families?: ExtrasolarFamily[];
	/** The ID of the galaxy that holds the Sun. Absent when the export has none. */
	home_galaxy?: number;
	/** Absent when the export has no planets. */
	planets?: ExtrasolarPlanets;
	/** Absent when the export has no matched sky cultures. */
	skycultures?: ExtrasolarSkyCultures;
	/** The 3D shapes of the nebulae; absent when the export has none. */
	shapes?: ExtrasolarShapes;
}

/** The `shapes` section: where the files are, which nebula has which, and the
 *  lines that light the shapes and the sprites. */
export interface ExtrasolarShapes {
	token: string;
	path: string;
	distribution?: string;
	index?: { id: number; file: string }[];
	lines?: Record<string, { display_per_cgs: number; rgb: [number, number, number]; k: number }>;
	/** The lines of a nebula row's light, as energy over H-alpha. */
	sprite_lines?: Record<string, number>;
}

/** A file whose header token is not the one `metadata.json` lists. */
export class ExtrasolarStaleError extends Error {
	constructor(path: string, found: string, expected: string) {
		super(`${path}: token ${found}, expected ${expected}`);
		this.name = 'ExtrasolarStaleError';
	}
}

/** A file that the host answered with an error status. */
export class ExtrasolarStatusError extends Error {
	constructor(
		url: string,
		readonly status: number
	) {
		super(`${url} returned ${status}`);
		this.name = 'ExtrasolarStatusError';
	}
}

/** A failure that the next read meets too: the host has no such file, or the
 *  file is from another export or does not decode. A timeout or a request turned away can pass. */
export function extrasolarPermanent(e: unknown): boolean {
	if (e instanceof ExtrasolarStaleError || e instanceof ContainerFormatError) return true;
	if (!(e instanceof ExtrasolarStatusError)) return false;
	return e.status >= 400 && e.status < 500 && e.status !== 408 && e.status !== 429;
}

/** Whether this host may fetch the files of a table or tree with this
 *  `distribution` (the same ladder as surface maps). */
export function extrasolarAllowed(entry: { distribution?: string }): boolean {
	return textureAllowed(entry.distribution);
}

/** Whether this host may show the images of galaxy `id`; with `id` null,
 *  whether it may show any galaxy's. */
export function galaxyImagesAllowed(
	images: Pick<GalaxyImages, 'tiers' | 'distribution'>,
	id: number | null
): boolean {
	const { tiers, distribution } = images;
	// An export without `tiers` gates every image on its strictest tier.
	if (!tiers) return extrasolarAllowed({ distribution });
	return id === null || extrasolarAllowed({ distribution: tiers[id] });
}

/** Fill a path pattern of `metadata.json`: `{name}`, `{level}`, `{pixel}`, `{id}`. */
export function extrasolarPath(pattern: string, fields: Record<string, string | number>): string {
	return pattern.replace(/\{(\w+)\}/g, (whole, key: string) => {
		const value = fields[key];
		if (value === undefined) throw new Error(`extrasolarPath: no ${key} for ${pattern}`);
		return String(value);
	});
}

export function extrasolarUrl(path: string, token: string, prefix = 'x'): string {
	return `${tilesBase()}/v1/${prefix}/${path}?v=${token}`;
}

let metadataBase: string | null = null;
let metadataPending: Promise<ExtrasolarMetadata | null> | null = null;

/**
 * `metadata.json`, once per base URL, or null where the host has no
 * extrasolar URL. A failure is not kept, so the next call tries again.
 */
export function fetchExtrasolarMetadata(): Promise<ExtrasolarMetadata | null> {
	const base = tilesBase();
	if (metadataPending && metadataBase === base) return metadataPending;
	metadataBase = base;
	if (base === '') {
		metadataPending = Promise.resolve(null);
		return metadataPending;
	}
	const p = (async () => {
		// This file has no token. A stale copy would hold old tokens, and the
		// reload that each file prompts would read the same copy again.
		const res = await fetchWithTimeout(`${base}/v1/x/metadata.json`, { cache: 'no-cache' });
		if (!res.ok) throw new Error(`extrasolar metadata.json returned ${res.status}`);
		const meta = (await res.json()) as ExtrasolarMetadata;
		if (meta.format !== EXTRASOLAR_FORMAT) {
			throw new Error(`extrasolar format ${meta.format}, this code reads ${EXTRASOLAR_FORMAT}`);
		}
		return meta;
	})();
	metadataPending = p;
	p.catch(() => {
		if (metadataPending === p) metadataPending = null;
	});
	return p;
}

const staleListeners = new Set<() => void>();
let staleReported = false;

/** Hear once when a file is from another export than `metadata.json`.
 *  Returns an unsubscribe. */
export function onExtrasolarStale(listener: () => void): () => void {
	staleListeners.add(listener);
	return () => staleListeners.delete(listener);
}

/** Throw {@link ExtrasolarStaleError} when a file's token is not the one that
 *  `metadata.json` lists, and tell the listeners once. */
export function checkExtrasolarToken(path: string, found: string, wanted: string): void {
	if (found === wanted) return;
	if (!staleReported) {
		staleReported = true;
		for (const listener of staleListeners) listener();
	}
	throw new ExtrasolarStaleError(path, found, wanted);
}

export interface ExtrasolarFetchOptions {
	signal?: AbortSignal;
	priority?: RequestPriority;
	/** The directory under `/v1/` that holds the file. Another export in the
	 *  same tree, such as `dust`, shares the token check and the stale prompt. */
	prefix?: string;
}

/**
 * Fetch one `.bin.gz` file, decode it and check its token. Rejects with
 * {@link ExtrasolarStaleError} on a token from another export.
 */
export async function fetchExtrasolarFile(
	path: string,
	token: string,
	options: ExtrasolarFetchOptions = {}
): Promise<Container> {
	const url = extrasolarUrl(path, token, options.prefix);
	const res = await fetchWithTimeout(url, { signal: options.signal, priority: options.priority });
	if (!res.ok) throw new ExtrasolarStatusError(url, res.status);
	// The server sends no Content-Encoding. The payload is decoded here, into its own buffer.
	const container = new Container(await gunzip(res).arrayBuffer());
	checkExtrasolarToken(path, container.token, token);
	return container;
}

/**
 * Fetch one `.json.gz` file and check the `token` field of its object.
 * Rejects with {@link ExtrasolarStaleError} on a token from another export.
 */
export async function fetchExtrasolarJson<T extends { token: string }>(
	path: string,
	token: string,
	options: ExtrasolarFetchOptions = {}
): Promise<T> {
	const url = extrasolarUrl(path, token, options.prefix);
	const res = await fetchWithTimeout(url, { signal: options.signal, priority: options.priority });
	if (!res.ok) throw new ExtrasolarStatusError(url, res.status);
	const value = await gunzipJson<T>(res);
	checkExtrasolarToken(path, value.token, token);
	return value;
}
