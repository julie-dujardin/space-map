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
	/** The unit's message slug; absent for a pure number. */
	unit?: string;
	/** The ramp goes by the logarithm of the value. Never on a relief. */
	log?: true;
	stops: readonly (readonly [number, string])[];
}

/** A ramp with no numbers, only a word at each end. */
export interface WordScale {
	ends: readonly [string, string];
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

/** What the block of a layer has besides its picture and its credit. */
export interface LayerFields {
	kind: string;
	name: string;
	scale?: MapScale;
	/** The layer has no picture: it colours the heights of the body. */
	from?: 'displacement';
	/** The zero of `scale`; absent where it is the zero of the height map. */
	datum?: HeightDatum;
}

/** A map in the index. A default or an alternate has no kind and no name. */
export interface SurfaceMapEntry {
	id: string;
	role: 'default' | 'alternate' | 'layer';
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

let index: Promise<MappedWorld[]> | null = null;

/** The worlds that have a choice of maps. Empty for an export with no index. */
export function fetchMappedWorlds(): Promise<MappedWorld[]> {
	index ??= (async () => {
		const response = await fetch(`${dataBase()}/v1/surface-maps.json`);
		if (response.status === 404) return [];
		if (!response.ok) throw new Error(`surface-maps.json: ${response.status}`);
		return mappedWorlds(await response.json());
	})().catch((err) => {
		index = null;
		throw err;
	});
	return index;
}
