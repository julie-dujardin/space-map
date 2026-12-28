/**
 * The surface maps a body has a choice of: the index of them, and the blocks
 * of the maps that instruments made (`docs/export-format/textures.md`).
 */

import { dataBase } from './data-base.ts';
import { textureAllowed, type TextureDistribution } from '#lib/host.ts';

/** Who observed a map: a craft, or each craft of a constellation. */
export interface MapObserver {
	id?: string;
	/** Slug of a constellation. */
	group?: string;
	instrument?: string;
	partial?: boolean;
}

/** Values against colours: linear in sRGB between the stops, flat past them. */
export interface NumericScale {
	/** A slug such as `kilometre`; absent for a pure number. */
	unit?: string;
	/** The ramp goes by the logarithm of the value. Never on a relief. */
	log?: true;
	stops: readonly (readonly [number, string])[];
}

/** A ramp with no numbers, only a word at each end. */
export interface WordScale {
	/** Slugs, such as `less` and `more`. */
	ends: readonly [string, string];
	/** Evenly spaced from the first end to the second. */
	colours: readonly string[];
}

/** The units of a map of units, such as a geologic one: those with the most
 *  ground, each named as the publication names it, in English. */
export interface ClassScale {
	classes: readonly { colour: string; label: string }[];
}

export type MapScale = NumericScale | WordScale | ClassScale;

/** The ellipsoid that heights are measured from, where the height map holds
 *  distances from the centre of the body. */
export interface HeightDatum {
	equatorial_radius_km: number;
	polar_radius_km: number;
}

/** The kinds of a layer, in the order that a list shows them. */
export const LAYER_KINDS = [
	'visible',
	'ultraviolet',
	'infrared',
	'radar',
	'composition',
	'relief',
	'fields',
	'geology',
	'historical'
] as const;

/** What the block of a layer has besides its picture and its credit. */
export interface LayerFields {
	/** What it shows, in one word for all worlds. `type` is its projection. */
	map_type: string;
	kind: string;
	name: string;
	scale?: MapScale;
	/** The layer has no picture: it colours the heights of the body. */
	from?: 'displacement';
	/** The zero of `scale`; absent where it is the zero of the height map. */
	datum?: HeightDatum;
}

/** A map in the index. Only a layer has a type, a kind and a name. */
export interface SurfaceMapEntry {
	id: string;
	role: 'default' | 'alternate' | 'layer';
	map_type?: string;
	kind?: string;
	name?: string;
	observers?: readonly MapObserver[];
	distribution?: TextureDistribution;
	artist_impression?: boolean;
}

/** A body with a choice of maps, as this embed may serve them. */
export interface MappedWorld {
	bodyId: string;
	/** The map that draws with no choice made; undefined where none may. */
	standard: SurfaceMapEntry | undefined;
	/** The maps that can draw in its place. */
	choices: readonly SurfaceMapEntry[];
}

/** The worlds of the index that have a choice this embed may serve. */
export function mappedWorlds(index: Readonly<Record<string, SurfaceMapEntry[]>>): MappedWorld[] {
	return Object.entries(index).flatMap(([bodyId, maps]) => {
		const served = maps.filter((map) => textureAllowed(map.distribution));
		// As `pickTexture` takes it: the best one that may be served.
		const standard = served.find((map) => map.role !== 'layer');
		const choices = served.filter((map) => map !== standard);
		return choices.length ? [{ bodyId, standard, choices }] : [];
	});
}

/** The map the reader put on `world`; undefined for its default. */
export function chosenMap(
	world: MappedWorld,
	chosen: Readonly<Record<string, string>>
): SurfaceMapEntry | undefined {
	return world.choices.find((map) => map.id === chosen[world.bodyId]);
}

/** Kept as the export has it: what this embed may serve can change. */
let index: Promise<Record<string, SurfaceMapEntry[]>> | null = null;

/** The worlds that have a choice of maps. Empty for an export with no index. */
export async function fetchMappedWorlds(): Promise<MappedWorld[]> {
	index ??= (async () => {
		const response = await fetch(`${dataBase()}/v1/surface-maps.json`);
		if (response.status === 404) return {};
		if (!response.ok) throw new Error(`surface-maps.json: ${response.status}`);
		return response.json();
	})().catch((err) => {
		index = null;
		throw err;
	});
	return mappedWorlds(await index);
}

/** What a surface map shows, as {@link fetchSurfaceMapTypes} lists it. */
export interface SurfaceMapType {
	/** What it shows, such as `gravity`, `elevation` or `cassini-1679`. A world
	 *  has one map of a type at most. */
	type: string;
	/** The group to list it under: `visible`, `ultraviolet`, `infrared`,
	 *  `radar`, `composition`, `relief`, `fields`, `geology` or `historical`. */
	kind: string;
}

/** A kind that is newer than this build goes last. */
function kindRank(kind: string): number {
	const rank = (LAYER_KINDS as readonly string[]).indexOf(kind);
	return rank < 0 ? LAYER_KINDS.length : rank;
}

/** The types of surface map that the world `bodyId` has besides its default
 *  map, or that any world has where it is left out. Group by group, and by name
 *  in a group. Empty for a world with its default map alone. Leaves out the maps
 *  this page may not draw: see `includeNonCommercial`. */
export async function fetchSurfaceMapTypes(bodyId?: string): Promise<SurfaceMapType[]> {
	const types = new Map<string, SurfaceMapType>();
	for (const world of await fetchMappedWorlds()) {
		if (bodyId !== undefined && world.bodyId !== bodyId) continue;
		for (const { map_type: type, kind } of world.choices) {
			if (type && kind) types.set(type, { type, kind });
		}
	}
	return [...types.values()].sort(
		(a, b) => kindRank(a.kind) - kindRank(b.kind) || (a.type < b.type ? -1 : 1)
	);
}
