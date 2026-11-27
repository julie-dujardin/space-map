/**
 * Baked minimaps of every planetary system, for the Planetary Systems
 * collection's tiles: the system page draws its map from the live scene, which
 * only holds the active system's moons. Fetched once and cached.
 */

import { dataBase } from '#lib/fetch/data-base.ts';
import { memoizedGzJson } from '#lib/fetch/gz.ts';

export interface PlanetarySystemsMapMoon {
	id: string;
	/** Semi-major axis in primary equatorial radii. */
	a_rp: number;
	/** Orbit tilt to the primary's equator [deg]; > 90 is retrograde. */
	tilt_deg: number;
	/** 0 → designation-only, drawn at the floor. */
	radius_km: number;
	color?: string;
}

export interface PlanetarySystemsMapEntry {
	primary: { id: string; radius_km: number };
	moons: PlanetarySystemsMapMoon[];
	rings: { inner_rp: number; outer_rp: number } | null;
	moon_count: number;
}

/** Keyed by barycenter id, else by the id of a host that orbits the Sun. */
export type PlanetarySystemsMapFile = Record<string, PlanetarySystemsMapEntry>;

export const fetchPlanetarySystemsMap = memoizedGzJson<PlanetarySystemsMapFile>(
	() => `${dataBase()}/v1/groups/__planetary_systems_map__.json.gz`,
	{ error: (res) => `Failed to fetch planetary systems map: ${res.status}` }
);
