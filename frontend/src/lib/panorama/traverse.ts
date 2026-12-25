/**
 * Where a panorama sits on its traverse: the product id that names it, the
 * neighbours it steps to along each pass of the track, and the ground-track
 * bearing and distance to each.
 */

import type { PanoramaEntry } from '#lib/fetch/objects/object-data.ts';
import { angularDistance, type LonLat } from '#lib/flatmap/geometry.ts';
import { hasHeading } from './minimap.ts';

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
	/** Panoramas on the other passes of the track through this place, and the
	 *  ones that list this place as such, so every step has a step back. */
	crossings: Neighbour[];
}

/** Names one neighbour, and the arrow that points at it: `crossing-<n>` is
 *  `crossings[n]`. */
export type ArrowKey = 'previous' | 'next' | `crossing-${number}`;

/** The neighbours that exist, each under the key of its arrow. */
export function arrowsOf(neighbours: Neighbours | null): { key: ArrowKey; n: Neighbour }[] {
	if (!neighbours) return [];
	const { previous, next, crossings } = neighbours;
	return [
		...(previous ? [{ key: 'previous' as const, n: previous }] : []),
		...(next ? [{ key: 'next' as const, n: next }] : []),
		...crossings.map((n, i) => ({ key: `crossing-${i}` as const, n }))
	];
}

/** A panorama closer than this stands on the same spot, with no direction to
 *  step in. */
const MIN_STEP_M = 1;
/** The track passes through a place when it comes closer than this. */
const PASS_M = 5;
/** The farthest panorama offered on another pass. */
const CROSSING_REACH_M = 100;
/** The least angle between a crossing and a nearer neighbour. */
const CROSSING_APART_DEG = 45;

/** Consecutive panoramas at one position, in metres east and north. */
interface Stop {
	x: number;
	y: number;
	entries: PanoramaEntry[];
}

/** The nearest entries before and after `current` on the same mission's
 *  traverse that stand somewhere else, and those on the other passes of the
 *  track. A rover often shoots many mosaics at one stop, so the adjacent rows
 *  of the mission-then-time list are mostly the same spot. */
export function neighboursOf(
	entries: PanoramaEntry[],
	current: PanoramaEntry,
	radiusKm: number
): Neighbours {
	const stops = stopsAround(
		entries.filter((e) => e.mission === current.mission),
		current,
		radiusKm
	);
	const here = stops.findIndex((s) => s.entries.some((e) => e.id === current.id));
	if (here < 0) return { previous: null, next: null, crossings: [] };
	const neighbour = (entry: PanoramaEntry): Neighbour => ({
		entry,
		distanceM: groundDistanceM(current, entry, radiusKm),
		bearingDeg: bearingDeg(current, entry)
	});
	const { previous, next } = alongTrack(stops, here);

	const targets = crossingsFrom(stops, here);
	const known = [previous, next, ...targets].filter((s) => s !== null);
	const back = stops
		.map((stop, i) => ({ stop, i, entry: widest(stop.entries) }))
		.filter(({ stop }) => gapM(stop, stops[here]) <= CROSSING_REACH_M + MIN_STEP_M)
		.filter(({ entry }) => entry !== null)
		.sort((a, b) => width(b.entry!) - width(a.entry!));
	for (const { stop, i, entry } of back) {
		if (known.some((k) => gapM(k, stop) < MIN_STEP_M)) continue;
		if (!crossingsFrom(stops, i).some((t) => gapM(t, stops[here]) < MIN_STEP_M)) continue;
		const target = { ...stop, entries: [entry!] };
		targets.push(target);
		known.push(target);
	}
	return {
		previous: previous && neighbour(previous.entries[previous.entries.length - 1]),
		next: next && neighbour(next.entries[0]),
		crossings: targets.map((t) => neighbour(t.entries[0]))
	};
}

/** The traverse on a plane that touches the ground at `origin`. */
function stopsAround(entries: PanoramaEntry[], origin: LonLat, radiusKm: number): Stop[] {
	const metresPerDeg = DEG * radiusKm * 1000;
	const shrink = Math.cos(origin.lat * DEG);
	const stops: Stop[] = [];
	let last: PanoramaEntry | null = null;
	for (const e of entries) {
		if (last && last.lat === e.lat && last.lon === e.lon) stops[stops.length - 1].entries.push(e);
		else {
			const dLon = ((((e.lon - origin.lon + 180) % 360) + 360) % 360) - 180;
			stops.push({
				x: dLon * shrink * metresPerDeg,
				y: (e.lat - origin.lat) * metresPerDeg,
				entries: [e]
			});
		}
		last = e;
	}
	return stops;
}

function gapM(a: Stop, b: Stop): number {
	return Math.hypot(a.x - b.x, a.y - b.y);
}

function alongTrack(stops: Stop[], at: number): { previous: Stop | null; next: Stop | null } {
	const nearest = (step: -1 | 1): Stop | null => {
		for (let j = at + step; j >= 0 && j < stops.length; j += step)
			if (gapM(stops[j], stops[at]) >= MIN_STEP_M) return stops[j];
		return null;
	};
	return { previous: nearest(-1), next: nearest(1) };
}

/** Where the other passes of the track lead from a stop: the first panorama
 *  each way along each, nearest first, leaving out any that lies in much the
 *  same direction as a nearer one or as the way the rover came or went. Each
 *  result holds the one panorama to open. */
function crossingsFrom(stops: Stop[], at: number): Stop[] {
	const here = stops[at];
	const outside = (i: number) => gapM(stops[i], here) >= PASS_M;
	let first = at;
	while (first > 0 && !outside(first)) first--;
	let last = at;
	while (last < stops.length - 1 && !outside(last)) last++;

	const found: Stop[] = [];
	for (let i = 0; i < stops.length - 1; i++) {
		if (i >= first && i < last) continue;
		if (distanceToLegM(here, stops[i], stops[i + 1]) >= PASS_M) continue;
		for (const j of [i, i + 1]) {
			if (!outside(j) || gapM(stops[j], here) > CROSSING_REACH_M) continue;
			const target = widestAround(stops, j);
			if (target) found.push(target);
		}
	}
	found.sort((a, b) => gapM(a, here) - gapM(b, here));

	const { previous, next } = alongTrack(stops, at);
	const taken = [previous, next].filter((s) => s !== null).map((s) => directionDeg(here, s));
	return found.filter((stop) => {
		const bearing = directionDeg(here, stop);
		if (taken.some((t) => Math.abs(((t - bearing + 540) % 360) - 180) < CROSSING_APART_DEG))
			return false;
		taken.push(bearing);
		return true;
	});
}

function directionDeg(from: Stop, to: Stop): number {
	return (Math.atan2(to.x - from.x, to.y - from.y) / DEG + 360) % 360;
}

/** Distance from a stop to the straight line between two others. */
function distanceToLegM(p: Stop, a: Stop, b: Stop): number {
	const dx = b.x - a.x;
	const dy = b.y - a.y;
	const length2 = dx * dx + dy * dy;
	const along = length2 > 0 ? ((p.x - a.x) * dx + (p.y - a.y) * dy) / length2 : 0;
	const t = Math.min(1, Math.max(0, along));
	return Math.hypot(a.x + dx * t - p.x, a.y + dy * t - p.y);
}

/** Degrees of horizon a panorama shows. */
function width(entry: PanoramaEntry): number {
	return entry.horizon_deg ?? 0;
}

/** The entry that shows the most horizon, null where none knows its heading:
 *  such a one has no arrows, so nothing would lead back. */
function widest(entries: PanoramaEntry[]): PanoramaEntry | null {
	return entries
		.filter(hasHeading)
		.reduce<PanoramaEntry | null>((best, e) => (best && width(best) >= width(e) ? best : e), null);
}

/** The widest panorama of the visit that holds `stops[at]`: the rover's small
 *  shuffles there make several stops of one place. */
function widestAround(stops: Stop[], at: number): Stop | null {
	const held = (i: number) => gapM(stops[i], stops[at]) < MIN_STEP_M;
	let from = at;
	while (from > 0 && held(from - 1)) from--;
	let to = at;
	while (to < stops.length - 1 && held(to + 1)) to++;
	const visit = stops.slice(from, to + 1);
	const entry = widest(visit.flatMap((s) => s.entries));
	return entry && { ...visit.find((s) => s.entries.includes(entry))!, entries: [entry] };
}

/** Where to draw marks that point along `bearings` so that neighbours sit at
 *  least `gapDeg` apart, each moved as little as possible. Every crowded group
 *  spreads evenly round its middle and keeps its order. */
export function spreadBearings(bearings: readonly number[], gapDeg: number): number[] {
	const order = bearings.map((_, i) => i).sort((a, b) => bearings[a] - bearings[b]);
	const n = order.length;
	// Unroll the circle from its widest opening, which no group reaches across.
	let start = 0;
	let widestGap = -1;
	for (let k = 0; k < n; k++) {
		const before = k > 0 ? bearings[order[k - 1]] : bearings[order[n - 1]] - 360;
		const gap = bearings[order[k]] - before;
		if (gap > widestGap) {
			widestGap = gap;
			start = k;
		}
	}
	// With `rank × gap` taken off, "far enough apart" is "in order", so groups
	// that fall out of order merge at their mean.
	const groups: { sum: number; count: number }[] = [];
	for (let rank = 0; rank < n; rank++) {
		const k = start + rank;
		const unrolled = bearings[order[k % n]] + (k >= n ? 360 : 0);
		let group = { sum: unrolled - rank * gapDeg, count: 1 };
		for (let last = groups.at(-1); last; last = groups.at(-1)) {
			if (last.sum / last.count <= group.sum / group.count) break;
			group = { sum: last.sum + group.sum, count: last.count + group.count };
			groups.pop();
		}
		groups.push(group);
	}
	const spread = new Array<number>(n);
	let rank = 0;
	for (const { sum, count } of groups)
		for (let i = 0; i < count; i++, rank++)
			spread[order[(start + rank) % n]] = (((sum / count + rank * gapDeg) % 360) + 360) % 360;
	return spread;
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
