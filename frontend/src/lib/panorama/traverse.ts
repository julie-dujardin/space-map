/**
 * Where a panorama sits on its traverse: the product id that names it, the
 * neighbours it steps to, and the ground-track bearing and distance to each.
 */

import type { PanoramaEntry } from '#lib/fetch/objects/object-data.ts';
import { angularDistance, type LonLat } from '#lib/flatmap/geometry.ts';

/** The product id, which names one panorama and no other. A stop held for
 *  days leaves several mosaics sharing a time and a place, so the time and
 *  place together do not. */
export function panoramaAt(entry: PanoramaEntry): string {
	return entry.id;
}

/** `<time>,<lat>,<lon>`, the key links used before product ids named them. */
function legacyAt(entry: PanoramaEntry): string {
	return `${entry.time},${entry.lat},${entry.lon}`;
}

export function findPanorama(entries: PanoramaEntry[], at: string | null): PanoramaEntry | null {
	if (!at) return null;
	// A shared link outlives the key it was written with, and the old key can
	// name several panoramas, so it lands on the first of them.
	return entries.find((e) => panoramaAt(e) === at || legacyAt(e) === at) ?? null;
}

export interface Neighbour {
	entry: PanoramaEntry;
	/** Ground distance from the current panorama, metres. */
	distanceM: number;
	/** Initial bearing to it, degrees clockwise from north. */
	bearingDeg: number;
}

export interface Neighbours {
	previous: Neighbour | null;
	next: Neighbour | null;
}

/** A panorama closer than this stands on the same spot, with no direction to
 *  step in. */
const MIN_STEP_M = 1;

/** The nearest entries before and after `current` on the same mission's
 *  traverse that stand somewhere else. A rover often shoots many mosaics at
 *  one stop, so the adjacent rows of the mission-then-time list are mostly
 *  the same spot. */
export function neighboursOf(
	entries: PanoramaEntry[],
	current: PanoramaEntry,
	radiusKm: number
): Neighbours {
	const i = entries.findIndex((e) => e.id === current.id);
	const nearest = (step: -1 | 1): Neighbour | null => {
		for (let j = i + step; j >= 0 && j < entries.length; j += step) {
			const e = entries[j];
			if (e.mission !== current.mission) return null;
			const distanceM = groundDistanceM(current, e, radiusKm);
			if (distanceM >= MIN_STEP_M)
				return { entry: e, distanceM, bearingDeg: bearingDeg(current, e) };
		}
		return null;
	};
	return { previous: nearest(-1), next: nearest(1) };
}

const DEG = Math.PI / 180;

/** Great-circle distance on a sphere of `radiusKm`, in metres. Rover steps
 *  are metres on a body thousands of kilometres across, so the ellipsoid's
 *  flattening changes nothing a reader would see. Any two places will do: a
 *  panorama is one, and so is a point a reader named. */
export function groundDistanceM(a: LonLat, b: LonLat, radiusKm: number): number {
	return angularDistance(a, b) * DEG * radiusKm * 1000;
}

/** Initial great-circle bearing from `a` to `b`, degrees clockwise from
 *  north; east-positive longitudes as the export lists them. */
export function bearingDeg(a: LonLat, b: LonLat): number {
	const lat1 = a.lat * DEG;
	const lat2 = b.lat * DEG;
	const dLon = (b.lon - a.lon) * DEG;
	const y = Math.sin(dLon) * Math.cos(lat2);
	const x = Math.cos(lat1) * Math.sin(lat2) - Math.sin(lat1) * Math.cos(lat2) * Math.cos(dLon);
	return (((Math.atan2(y, x) / DEG) % 360) + 360) % 360;
}
