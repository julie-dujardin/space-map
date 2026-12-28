import type { MeshStandardMaterial } from 'three';
import type { LayerFields } from '#lib/fetch/surface-maps.ts';
import { pickTexture, textureAllowed, type TextureDistribution } from '#lib/host.ts';
import { MAP_LIGHT } from '#lib/scene/objects/surface/photometry.ts';
import { sceneSettings } from '#lib/scene/settings.svelte.ts';
import type { BodyObjects } from '#lib/scene/types.ts';

interface Candidate {
	id: string;
	map_type?: string;
	distribution?: TextureDistribution;
	/** It stands in for a better map that may not be served, and is no choice. */
	fallback_only?: boolean;
}

/** The map wanted in place of the best one: a type or the id of a map, null for
 *  the best one, undefined to leave it to the settings. */
export type SurfaceChoice = string | null | undefined;

/** What a picked map has besides its own block. */
export interface PickFields extends Partial<LayerFields> {
	/** A choice put it there, in place of the map that draws by itself. */
	chosen?: boolean;
}

/**
 * The map of the body `bodyId` to draw: the one of `choice` where this embed may
 * serve it, else the best one of `ranked` that it may. `layers` draw only when
 * they are chosen.
 */
export function pickSurface<T extends Candidate>(
	bodyId: string,
	ranked: readonly (T | undefined)[],
	layers: readonly (T & LayerFields)[] = [],
	choice?: SurfaceChoice
): (T & PickFields) | undefined {
	const best = pickTexture(ranked);
	const wanted = choice === undefined ? sceneSettings().surfaceMaps?.[bodyId] : choice;
	if (!wanted || wanted === best?.id) return best;
	const map = [...ranked, ...layers].find(
		(candidate) => candidate && (candidate.id === wanted || candidate.map_type === wanted)
	);
	if (!map || map.fallback_only || !textureAllowed(map.distribution)) return best;
	return { ...map, chosen: true };
}

/**
 * The map that the ground of `bo` looks like now. A choice stands at once, but
 * the picture before it stays until the new one is in. Undefined under the
 * picture of a host. Bare ground goes with the map to come.
 */
export function shownMap(bo: BodyObjects): BodyObjects['surfaceMap'] {
	const picture = (bo.mesh?.material as MeshStandardMaterial | undefined)?.map;
	if (picture && picture === bo.appearance?.surfaceMap) return undefined;
	return picture && !bo.surfaceMap?.from ? bo.pictureMap : bo.surfaceMap;
}

/** Whether the terrain stands out under `map`. Under a map of anything but the
 *  look or the height of the ground, its shadows read as data. */
export function showsTerrain(map: PickFields | undefined): boolean {
	return !map?.kind || map.kind === 'visible' || map.kind === 'relief';
}

/** Whether the ground of `bo` has names drawn on it, as an old chart does. Our
 *  own names, craft and traverses on that ground hide, but for the selected one. */
export function hasOwnNames(bo: BodyObjects): boolean {
	return shownMap(bo)?.kind === 'historical';
}

/** The light on `map`, one of `MAP_LIGHT`. A chosen map of anything but the look
 *  of the ground is data, and a relief needs the Sun to stand out. */
export function mapLight(map: PickFields | undefined): number {
	if (!map?.chosen || !map.kind || map.kind === 'visible') return MAP_LIGHT.sun;
	return map.kind === 'relief' ? MAP_LIGHT.held : MAP_LIGHT.even;
}
