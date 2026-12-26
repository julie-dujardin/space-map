/**
 * `/view` — every traverse that has panorama coverage, one card per probe.
 *
 * Client-rendered: the loader fetches `/data`, which collides with the
 * `[type]/[id]` route under SSR (same reason as the credits page).
 */

import { fetchObjectDetail, isViewable } from '#lib/fetch/objects/object-data.ts';
import { traverseCrewNames, traversesOf, type Traverse } from '#lib/panorama/traverses.ts';
import { fetchPanoramaIndex } from '#lib/fetch/panoramas.ts';
import { meanRadiusKm } from '#lib/fetch/objects/physical.ts';
import type { PageLoad } from './$types';

export const ssr = false;

/** How much coverage the gallery holds, for the line under the title. */
export interface GallerySummary {
	panoramas: number;
	probes: number;
	worlds: number;
}

/** A body and the traverses recorded on it. */
export interface CoveredBody {
	id: string;
	name: string;
	/** Mean radius, kilometres; sizes each map's scale bar. */
	radiusKm: number;
	/** Whether the body has a map to draw its traverses on. */
	hasMap: boolean;
	traverses: Traverse[];
}

/** What the gallery draws, once the index and every body behind it answer. */
export interface GalleryData {
	bodies: CoveredBody[];
	summary: GallerySummary;
}

/**
 * The gallery as assembled this session.
 *
 * Assembling it reads the detail bundle of every world and every craft on the
 * index — 25 buckets, against a bundle LRU that holds 24 — so the LRU cannot
 * hold the working set and every pass re-downloads and re-parses all of it.
 * Held the same way one body's traverses are, and for the same reason: the
 * gallery is walked into and back out of, and the index does not change while
 * the page is up.
 */
let held: Promise<GalleryData> | null = null;

// The gallery is handed over unresolved: the page draws its frame the moment
// the row is clicked and fills in when the index and the bodies land.
export const load: PageLoad = ({ fetch }) => ({ gallery: gallery(fetch) });

function gallery(fetch: typeof globalThis.fetch): Promise<GalleryData> {
	if (held) return held;
	const built = buildGallery(fetch);
	const pending = built.then(({ data }) => data);
	held = pending;
	// A failure is not an answer to keep: the next load reads it all again.
	const drop = () => {
		if (held === pending) held = null;
	};
	built.then(({ complete }) => {
		if (!complete) drop();
	}, drop);
	return pending;
}

/** `complete`: every body of the index answered. */
async function buildGallery(
	fetch: typeof globalThis.fetch
): Promise<{ data: GalleryData; complete: boolean }> {
	const summaries = await fetchPanoramaIndex(fetch);

	// The craft that drove each traverse, so a card can borrow its name. Keyed
	// the way traverses are grouped — by body and mission both, since a slug is
	// only unique within the body it was recorded on.
	const probes = new Map<string, string>();
	for (const body of summaries)
		for (const summary of body.missions)
			if (summary.probe) probes.set(`${body.id}/${summary.mission}`, summary.probe);
	// Bodies and the craft on them, all at once: one waits on the other only
	// through the index, which is already in hand.
	const [details, crews] = await Promise.all([
		Promise.all(summaries.map((body) => fetchObjectDetail(body.id).catch(() => null))),
		Promise.all(summaries.map((body) => traverseCrewNames(body)))
	]);
	const bodies: CoveredBody[] = [];
	// A craft counts once however many bodies or traverses carry it; a traverse
	// with no probe on record stands for itself.
	const counted = new Set<string>();
	let panoramas = 0;
	for (const [i, detail] of details.entries()) {
		const global = detail?.global;
		if (!global) continue;
		const crew = crews[i];
		const traverses = traversesOf((global.panoramas ?? []).filter(isViewable), (mission) =>
			crew.get(mission)
		);
		if (!traverses.length) continue;
		for (const traverse of traverses) {
			const key = `${global.id}/${traverse.mission}`;
			counted.add(probes.get(key) ?? key);
			panoramas += traverse.entries.length;
		}
		bodies.push({
			id: global.id,
			name: detail?.localized?.name ?? global.name ?? global.id,
			radiusKm: meanRadiusKm(global) ?? 0,
			hasMap: !!global.map_texture_available,
			traverses
		});
	}
	// Bodies with no panoramas left are data moving on. A body that did not load is
	// a failure where the others leave nothing to show.
	if (!bodies.length && details.some((detail) => !detail?.global))
		throw new Error('No body of the panorama index loaded');
	const summary: GallerySummary = {
		panoramas,
		probes: counted.size,
		worlds: bodies.length
	};
	return { data: { bodies, summary }, complete: !details.includes(null) };
}
