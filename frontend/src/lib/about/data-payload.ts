/**
 * Shape of `/v1/about-data.json` and the figures /about/data draws from it.
 * Mirror of `data/src/space_map_data/export/about_data.py`.
 */

import type { LayerFields } from '#lib/fetch/surface-maps.ts';
import { dataBase } from '#lib/fetch/data-base.ts';
import { LITERATURE, STAR_SYSTEMS } from '#lib/fetch/extrasolar/lookup.ts';

export type MapLayer = 'surface' | 'clouds' | 'night' | 'specular' | 'topography';

/** Where a ring or a model comes from. */
export interface Credit {
	/** The page of the source. A model can have none. */
	source?: string;
	organisation: string;
	attribution?: string;
	/** The works of a map made from several, which the other fields join. */
	credits?: MapCredit[];
}

/** Where a map or a patch comes from. */
export interface MapCredit extends Credit {
	source: string;
}

/** A whole-globe image of a map. */
export interface MapTier {
	name: string;
	width: number;
	height: number;
	/** All frames of the map together. */
	size_bytes: number;
	/** Ground size of a pixel at the equator. Absent for a body of unknown size. */
	m_per_px?: number;
}

/** One source of a tile pyramid. `detail` gives a colour map its fine detail. */
export interface MapSource {
	role: 'base' | 'inset' | 'detail';
	/** Pixels around the equator at the pixel size of the source. */
	width: number;
	m_per_px?: number;
	/** South and north edge, for a source that covers a band. */
	lat_range?: [number, number];
}

/** An area where a pyramid goes deeper than its finest level. */
export interface MapPatch extends MapCredit {
	id: string;
	name: string;
	max_level: number;
	m_per_px?: number;
	lat: number;
	lon: number;
	width_km?: number;
	height_km?: number;
	tiles: number;
	size_bytes: number;
	/** The meshes of what stands on its ground. */
	structures?: { tiles: number; size_bytes: number; credits: Credit[] };
}

export interface MapPyramid {
	max_level: number;
	/** Size of the finest level, in pixels. */
	width: number;
	height: number;
	m_per_px?: number;
	/** The map and its two polar caps, without the patches. */
	tiles: number;
	size_bytes: number;
	sources: MapSource[];
	/** Height maps only: the step of the tile format. */
	height_step_m?: number;
	/** The vertical accuracy that the source of a height map states. */
	height_accuracy_m?: number;
	/** The same between nearby points on gentle slopes. */
	height_accuracy_nearby_m?: number;
	patches?: MapPatch[];
}

/** Its credit is that of its pyramid, which can have another source than the
 *  whole-globe images. */
export interface WorldMap extends MapCredit {
	id: string;
	layer: MapLayer;
	/** A map ranked below the best map of its body. */
	alternate?: true;
	/** The map it is, where an instrument made it to be chosen in place of the
	 *  body's own. */
	instrument?: Pick<LayerFields, 'kind' | 'name'>;
	/** Present for a map of more than one frame. */
	frames?: number;
	/** Coarsest first. */
	tiers: MapTier[];
	/** Height maps only: the step of the whole-globe images. */
	height_step_m?: number;
	tiles?: MapPyramid;
}

export interface World {
	id: string;
	name: string;
	radius_km?: number;
	/** A giant planet: its `surface` map shows its cloud top. */
	no_surface?: true;
	maps: WorldMap[];
}

/** `id` and `name` are null for the bodies that belong to no planetary system. */
export interface DataSystem {
	id: string | null;
	/** The global name of the page of its planet; `AboutData.names` has the
	 *  others, by the system's `id`. */
	name: string | null;
	/** The planet that the system takes its name from. */
	primary_id?: string;
	worlds: World[];
}

/** One bundle of the rings of a world. */
export interface Ring {
	/** `inner`, `primary` or `outer`. */
	id: string;
	/** From the centre of the body. */
	inner_radius_km: number;
	outer_radius_km: number;
	samples: number;
	/** Radial distance between two samples. */
	km_per_sample: number;
	size_bytes: number;
	sources: Credit[];
}

export interface RingWorld {
	id: string;
	name: string;
	/** Innermost first. */
	rings: Ring[];
}

/** One file of a model. */
export interface ModelTier {
	name: string;
	triangles: number;
	size_bytes: number;
}

export interface Model {
	slug: string;
	/** The low file, then the high one. */
	tiers: ModelTier[];
	/** Longest dimension of the object. Absent for a craft with no measured size. */
	extent_m?: number;
	sources: Credit[];
}

/** The measured shape of a world. */
export interface ShapeModel extends Model {
	provenance: string;
}

export interface ShapeWorld {
	id: string;
	name: string;
	models: ShapeModel[];
}

/** A model of a craft, or of another object that is not a world. */
export interface CraftModel extends Model {
	/** Objects that the map draws with the model. */
	objects: number;
	/** That object, where there is one. */
	object?: { id: string; name: string };
}

export interface CraftGroup {
	kind: string;
	models: CraftModel[];
}

/** The shapes from light curves, as one row. */
export interface LightcurveModels {
	models: number;
	worlds: number;
	triangles: number;
	size_bytes: number;
	sources: Credit[];
}

export interface DataModels {
	worlds: ShapeWorld[];
	craft: CraftGroup[];
	lightcurve?: LightcurveModels;
}

/** A source of a kind of object, and the number of its items it feeds. */
export interface ObjectSource {
	/** An archive id, a provider key, `pck`, `damit`, `taxonomy:<id>` or a
	 *  catalogue of the star panels. */
	key: string;
	objects: number;
}

/** One kind of object: a type of the export, with the spacecraft split into
 *  Earth satellites and probes. An object of the extrasolar catalogue is a
 *  star, a resolved star system or a planet. */
export interface ObjectKind {
	id: string;
	count: number;
	size_bytes: number;
	/** The part of the size in position files. */
	position_bytes?: number;
	/** Items with a description or an article of their own, by language. `any`
	 *  counts each item once. Absent for a part of other kinds. */
	localized?: Record<string, number>;
	/** The kinds that also count these objects, for the white dwarfs, neutron
	 *  stars and black holes. No sum of the kinds adds this one. */
	part_of?: string[];
	/** Most items first. */
	sources: ObjectSource[];
	/** The distinct works that the entries cite. */
	works?: number;
	/** Ring systems only. The count is of their rings, gaps and arcs. */
	systems?: number;
}

export interface AboutData {
	generated_at: string;
	/** Language → row id (a system's `id`, an object id) → its name in that
	 *  language, where it differs from the global `name` of the row. */
	names: Record<string, Record<string, string>>;
	/** Bodies with a map, a ring or a shape model. Shapes from light curves do
	 *  not count. */
	worlds: number;
	/** Bytes of the raw downloads. Absent from a file of an older export. */
	download_bytes?: number;
	objects: ObjectKind[];
	/** The maps. */
	systems: DataSystem[];
	rings: RingWorld[];
	models: DataModels;
}

const STAR = 'star';
const BLACK_HOLE = 'black_hole';
const SUPERMASSIVE = 'supermassive_black_hole';

/** The kinds as the table lists them, with every black hole in one row and in
 *  no other. The export counts the stellar ones in the stars too. It counts
 *  the supermassive ones in the row of the black holes, but their bytes and
 *  the sources of their pages only in a row of their own. */
export function objectRows(kinds: readonly ObjectKind[]): ObjectKind[] {
	const holes = kinds.find((kind) => kind.id === BLACK_HOLE);
	if (!holes?.part_of) return [...kinds];
	const { part_of: counted, ...own } = holes;
	const supermassive = counted.includes(SUPERMASSIVE)
		? kinds.find((kind) => kind.id === SUPERMASSIVE)
		: undefined;
	const listed = new Set(holes.sources.map((source) => source.key));
	const merged: ObjectKind = {
		...own,
		size_bytes: holes.size_bytes + (supermassive?.size_bytes ?? 0),
		sources: [
			...holes.sources,
			...(supermassive?.sources ?? []).filter((source) => !listed.has(source.key))
		].sort((a, b) => b.objects - a.objects)
	};
	const stellar = counted.includes(STAR) ? holes.count - (supermassive?.count ?? 0) : 0;
	return kinds.flatMap((kind) => {
		if (kind === supermassive) return [];
		if (kind === holes) return [merged];
		return kind.id === STAR ? [{ ...kind, count: kind.count - stellar }] : [kind];
	});
}

/** What the row of a map states. Patches are rows of their own. */
export interface MapFigures {
	m_per_px?: number;
	width?: number;
	height?: number;
	/** Absent for a map with no pyramid. */
	tiles?: number;
	size_bytes: number;
}

/** The pyramid of a map where it has one, else its finest whole-globe image.
 *  The size counts both: the images stay as the fallback of the tiles. */
export function mapFigures(map: WorldMap): MapFigures {
	const tierBytes = map.tiers.reduce((sum, tier) => sum + tier.size_bytes, 0);
	const pyramid = map.tiles;
	if (pyramid) {
		return {
			m_per_px: pyramid.m_per_px,
			width: pyramid.width,
			height: pyramid.height,
			tiles: pyramid.tiles,
			size_bytes: pyramid.size_bytes + tierBytes
		};
	}
	const finest = map.tiers.at(-1);
	return {
		m_per_px: finest?.m_per_px,
		width: finest?.width,
		height: finest?.height,
		size_bytes: tierBytes
	};
}

/** What limits the heights of a map: the step of its format, or the accuracy
 *  of its source. */
export type HeightLimit =
	| { by: 'step'; metres: number }
	| { by: 'source'; metres: number; nearby?: number };

/** Undefined for a pyramid whose source states no accuracy: its 16-bit step
 *  would pass for one. */
export function heightLimit(map: WorldMap): HeightLimit | undefined {
	const { height_step_m: step } = map.tiles ?? map;
	if (step === undefined) return undefined;
	if (!map.tiles) return { by: 'step', metres: step };
	const { height_accuracy_m: accuracy, height_accuracy_nearby_m: nearby } = map.tiles;
	if (accuracy === undefined) return undefined;
	return accuracy < step
		? { by: 'step', metres: step }
		: { by: 'source', metres: accuracy, nearby };
}

/** What the row of a model states. */
export interface ModelFigures {
	triangles: number;
	/** Present where the low file has another count. */
	low_triangles?: number;
	size_bytes: number;
}

/** The high file gives the triangles. The size counts each file. */
export function modelFigures(model: Model): ModelFigures {
	const triangles = model.tiers.at(-1)?.triangles ?? 0;
	const low = model.tiers[0]?.triangles;
	return {
		triangles,
		low_triangles: low === triangles ? undefined : low,
		size_bytes: model.tiers.reduce((sum, tier) => sum + tier.size_bytes, 0)
	};
}

/** Latitude bands joined where they touch, south to north. */
function mergedBands(bands: [number, number][]): [number, number][] {
	const out: [number, number][] = [];
	for (const [south, north] of [...bands].sort((a, b) => a[0] - b[0])) {
		const last = out.at(-1);
		if (last && south <= last[1]) last[1] = Math.max(last[1], north);
		else out.push([south, north]);
	}
	return out;
}

/**
 * The sources of a pyramid that a reader can tell apart: one entry for each
 * role and pixel size. Empty for a pyramid of one source, which its own row
 * already states. Sources that cover the body between them carry no band.
 */
export function listedSources(pyramid: MapPyramid): MapSource[] {
	const groups = new Map<string, MapSource[]>();
	for (const source of pyramid.sources) {
		const key = `${source.role}:${source.width}`;
		groups.set(key, [...(groups.get(key) ?? []), source]);
	}
	if (groups.size < 2) return [];
	return [...groups.values()].map((sources) => {
		const { role, width, m_per_px } = sources[0];
		const listed: MapSource = { role, width, m_per_px };
		const ranges = sources.flatMap((source) => (source.lat_range ? [source.lat_range] : []));
		if (ranges.length < sources.length) return listed;
		const bands = mergedBands(ranges.map(([south, north]) => [south, north]));
		const south = bands[0][0];
		const north = bands[bands.length - 1][1];
		// Bands with a gap between them are stated by their outer edges.
		return south <= -90 && north >= 90 && bands.length === 1
			? listed
			: { ...listed, lat_range: [south, north] };
	});
}

/** The patches of a map, those of one source at one pixel size together. */
export function patchesBySource(patches: readonly MapPatch[]): MapPatch[][] {
	const groups = new Map<string, MapPatch[]>();
	for (const patch of patches) {
		const { source, organisation, attribution, m_per_px } = patch;
		const key = JSON.stringify([source, organisation, attribution, m_per_px]);
		groups.set(key, [...(groups.get(key) ?? []), patch]);
	}
	return [...groups.values()];
}

export interface DataTotals {
	objects: number;
	worlds: number;
	maps: number;
	patches: number;
	tiles: number;
	rings: number;
	models: number;
	size_bytes: number;
	datasets: number;
}

/** Object source keys that stand for papers. A row lists them as its cited works. */
export const PAPER_SOURCES: ReadonlySet<string> = new Set([LITERATURE, 'xrb-papers']);

// Object source keys that stand for many works or catalogues, not for one.
const UMBRELLA_SOURCES = new Set([...PAPER_SOURCES, STAR_SYSTEMS]);

/** The distinct sources of the objects, maps, rings and world shapes. A craft
 *  model is a model, not a dataset. */
function datasetCount(data: AboutData): number {
	const sources = new Set<string | undefined>();
	for (const key of data.objects.flatMap((kind) => kind.sources.map((source) => source.key))) {
		// An archive gives orbits, classes and other values: one dataset.
		if (!UMBRELLA_SOURCES.has(key)) sources.add(key.replace(/^(orbit|taxonomy):/, ''));
	}
	for (const map of data.systems.flatMap((system) => system.worlds).flatMap((w) => w.maps)) {
		sources.add(map.source);
		for (const credit of map.credits ?? []) sources.add(credit.source);
		for (const patch of map.tiles?.patches ?? []) {
			sources.add(patch.source);
			for (const credit of patch.structures?.credits ?? []) sources.add(credit.source);
		}
	}
	for (const credit of data.rings.flatMap((world) => world.rings).flatMap((r) => r.sources)) {
		sources.add(credit.source);
	}
	for (const model of data.models.worlds.flatMap((world) => world.models)) {
		for (const credit of model.sources) sources.add(credit.source);
	}
	sources.delete(undefined);
	return sources.size;
}

export function totals(data: AboutData): DataTotals {
	const sum: DataTotals = {
		objects: 0,
		worlds: data.worlds,
		maps: 0,
		patches: 0,
		tiles: 0,
		rings: 0,
		models: 0,
		size_bytes: 0,
		datasets: datasetCount(data)
	};
	for (const kind of data.objects) {
		if (kind.part_of) continue;
		sum.objects += kind.count;
		sum.size_bytes += kind.size_bytes;
	}
	for (const system of data.systems) {
		for (const world of system.worlds) {
			for (const map of world.maps) {
				const figures = mapFigures(map);
				sum.maps += 1;
				sum.tiles += figures.tiles ?? 0;
				sum.size_bytes += figures.size_bytes;
				for (const patch of map.tiles?.patches ?? []) {
					sum.patches += 1;
					sum.tiles += patch.tiles + (patch.structures?.tiles ?? 0);
					sum.size_bytes += patch.size_bytes + (patch.structures?.size_bytes ?? 0);
				}
			}
		}
	}
	for (const ring of data.rings.flatMap((world) => world.rings)) {
		sum.rings += 1;
		sum.size_bytes += ring.size_bytes;
	}
	const listed: Model[] = [
		...data.models.worlds.flatMap((world) => world.models),
		...data.models.craft.flatMap((group) => group.models)
	];
	for (const model of listed) {
		sum.models += 1;
		sum.size_bytes += modelFigures(model).size_bytes;
	}
	sum.models += data.models.lightcurve?.models ?? 0;
	sum.size_bytes += data.models.lightcurve?.size_bytes ?? 0;
	return sum;
}

let report: Promise<AboutData> | undefined;

async function readAboutData(fetch: typeof globalThis.fetch): Promise<AboutData> {
	const res = await fetch(`${dataBase()}/v1/about-data.json`);
	if (!res.ok) throw new Error(`Failed to load about-data.json: ${res.status}`);
	const data = (await res.json()) as AboutData;
	// A host or a cache can hold a file from an older export, which has no
	// objects or no names.
	if (!data.objects || !data.names) throw new Error('about-data.json is older than the page');
	return data;
}

/** The report, read once. A read that fails is tried again on the next call.
 *  A route load passes its own `fetch`. */
export function fetchAboutData(fetch = globalThis.fetch): Promise<AboutData> {
	report ??= readAboutData(fetch).catch((e: unknown) => {
		report = undefined;
		throw e;
	});
	return report;
}
