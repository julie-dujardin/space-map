/** A body's panorama coverage as the galleries draw it: one traverse per craft,
 *  carrying only the stops a reader can open. */

import { fetchObjectDetail, type PanoramaEntry } from '#lib/fetch/objects/object-data.ts';
import { fetchGroupDetail } from '#lib/fetch/groups/details.ts';
import { fetchPanoramaIndex, type PanoramaBodySummary } from '#lib/fetch/panoramas.ts';
import * as m from '#lib/paraglide/messages.js';
import { capitalize } from '#lib/search/format.ts';

export interface Traverse {
	mission: string;
	/** The name of the page it belongs to, else the slug the pipeline minted. */
	name: string;
	/** In the order the bundle publishes them, which is time order. */
	entries: PanoramaEntry[];
}

/**
 * The traverses of one body. `entries` must hold only the stops a reader can
 * open, so callers filter with `isViewable` first. `name` gives the name
 * of a mission's traverse.
 */
export function traversesOf(
	entries: readonly PanoramaEntry[],
	name: (mission: string) => string | undefined
): Traverse[] {
	const byMission = new Map<string, PanoramaEntry[]>();
	for (const entry of entries) {
		const mission = entry.mission ?? '';
		let list = byMission.get(mission);
		if (!list) byMission.set(mission, (list = []));
		list.push(entry);
	}
	return [...byMission].map(([mission, found]) => ({
		mission,
		name: name(mission) ?? capitalize(mission),
		entries: found
	}));
}

/** What to call each of a body's traverses, by mission. */
export async function traverseNames(
	summary: PanoramaBodySummary | undefined
): Promise<Map<string, string>> {
	const pairs = await Promise.all(
		(summary?.missions ?? []).map(
			async ({ mission, page }) => [mission, await pageName(page)] as const
		)
	);
	return new Map(pairs.filter((p): p is readonly [string, string] => !!p[1]));
}

/** What to call one traverse, for a view of one panorama: it reads one page,
 *  not the page of every traverse on the body. */
export async function traverseName(bodyId: string, mission: string): Promise<string | undefined> {
	const body = await fetchPanoramaIndex().then(
		(bodies) => bodies.find((b) => b.id === bodyId),
		() => undefined
	);
	return pageName(body?.missions.find((mm) => mm.mission === mission)?.page);
}

/** The name of the page a traverse belongs to. Undefined where the index links
 *  none. */
async function pageName(page: string | undefined): Promise<string | undefined> {
	if (!page) return undefined;
	if (page.startsWith('mission-')) {
		const detail = await fetchGroupDetail(page).catch(() => null);
		return detail?.localized?.name;
	}
	const detail = await fetchObjectDetail(page).catch(() => null);
	return detail?.localized?.name ?? detail?.global?.name;
}

/** Held per body: the gallery is walked into and back out of as panoramas open
 *  and close, and the index and the craft pages behind it do not change while
 *  the page is up. */
const byBody = new Map<string, Promise<Traverse[]>>();

/** One body's traverses, named, for a page that is about that body alone. */
export function bodyTraverses(
	bodyId: string,
	entries: readonly PanoramaEntry[]
): Promise<Traverse[]> {
	const held = byBody.get(bodyId);
	if (held) return held;
	const found = (async () => {
		const summary = await fetchPanoramaIndex()
			.then((bodies) => bodies.find((b) => b.id === bodyId))
			.catch(() => undefined);
		const names = await traverseNames(summary);
		return traversesOf(entries, (mission) => names.get(mission));
	})();
	byBody.set(bodyId, found);
	return found;
}

/** The years a traverse spans, or the one year it sits in. */
export function traverseYears(entries: readonly { time: string }[]): string {
	const start = new Date(entries[0].time).getUTCFullYear();
	const end = new Date(entries[entries.length - 1].time).getUTCFullYear();
	return start === end
		? String(start)
		: m.panorama_gallery_years({ start: String(start), end: String(end) });
}
