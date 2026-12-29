/**
 * When the map can place an object. The answer comes from the `coverage`
 * block the pipeline writes on each bundle, and from nothing else: a field
 * such as a launch date or an orbit block does not say what the position
 * files hold.
 */

import {
	fetchMetadata,
	isDateSegmented,
	lastCoveredMs,
	majorSpan,
	zoneLayers
} from '#lib/fetch/metadata.ts';
import { fetchObjectDetail, type GlobalObjectData } from '#lib/fetch/objects/object-data.ts';
import { tdbToUtc, unixMsToJD } from '#lib/time/jd.ts';
import { EXTRASOLAR_PREFIX, isStarObjectId, planetOfObjectId } from './extrasolar/ids';
import { extrasolarLookup, hasDistance } from './extrasolar/lookup';
import { planetCatalogue } from './extrasolar/planets';

/** A span of dates, in app (UTC) JD. An open side is infinite. */
export type CoverageWindow = [start: number, end: number];

/** An arrival stays this far inside a window (one minute): its last instant
 *  has no sample, and a playing clock must not leave it at once. */
const EDGE_INSET_JD = 1 / 1440;

/** True when the map can place the object at some date. */
export function canBePlaced(global: GlobalObjectData | null | undefined): boolean {
	return (global?.coverage?.windows.length ?? 0) > 0;
}

/** The span of the planets' ephemeris. Past it the map has no Solar System. */
export async function ephemerisSpan(): Promise<CoverageWindow> {
	return majorSpan(await fetchMetadata()) ?? [-Infinity, Infinity];
}

/** Last date the Earth zone places a satellite at. The open end of a tracked
 *  satellite stops there: the zone grows each day, the bundle does not. */
async function earthZoneEndJd(): Promise<number> {
	const earth = (await fetchMetadata()).position.zones.earth;
	const zoom = earth && zoneLayers(earth).find((l) => isDateSegmented(l.data))?.data;
	return zoom && isDateSegmented(zoom) ? unixMsToJD(lastCoveredMs(zoom)) : Infinity;
}

/**
 * The spans the map can place `id` in, sorted. Empty: it has no place at any date.
 *
 * A satellite placed from its TLE has windows in UTC, like the clock. For the
 * others, an end is a bound of the position files, in TDB. A start can be one
 * too, or the launch or discovery date, in UTC. A start stays as it is: read
 * as UTC, a TDB start is 69 s inside the true one.
 *
 * Outside {@link ephemerisSpan} nothing in the Solar System has a place, so its
 * objects have no window there.
 */
export async function coverageOf(id: string): Promise<CoverageWindow[]> {
	// A planet of another star is on its orbit at every date, where its host has a place.
	const planet = planetOfObjectId(id);
	if (planet) {
		const host = (await planetCatalogue.index())?.host(planet.host);
		const placed = !!host && host.position !== null && host.planets.includes(planet.n);
		return placed ? [[-Infinity, Infinity]] : [];
	}
	// A star's place does not move with the date; one without a distance has none.
	if (isStarObjectId(id)) {
		const result = await extrasolarLookup.live(id.slice(EXTRASOLAR_PREFIX.length));
		const placed = result.kind === 'live' && hasDistance(result.record);
		return placed ? [[-Infinity, Infinity]] : [];
	}
	const detail = await fetchObjectDetail(id, false);
	const windows = detail.global?.coverage?.windows ?? [];
	const tle = detail.global?.orbit?.scale === 'planet';
	const openEnd = tle ? await earthZoneEndJd() : Infinity;
	const [first, last] = await ephemerisSpan();
	return windows
		.map(
			([start, end]): CoverageWindow => [
				Math.max(start ?? -Infinity, first),
				Math.min(end == null ? openEnd : tle ? end : tdbToUtc(end), last)
			]
		)
		.filter(([start, end]) => end > start);
}

/** The date nearest `jd` that a window covers: `jd` itself when one holds it,
 *  else just inside the nearest edge. Null when there is no window. */
export function nearestCoveredJd(windows: CoverageWindow[], jd: number): number | null {
	let best: number | null = null;
	for (const [start, end] of windows) {
		if (jd > start && jd < end) return jd;
		const inset = Math.min(EDGE_INSET_JD, (end - start) / 2);
		const edge = jd <= start ? start + inset : end - inset;
		if (best === null || Math.abs(edge - jd) < Math.abs(best - jd)) best = edge;
	}
	return best;
}
