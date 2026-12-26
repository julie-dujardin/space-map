/** A body's panorama coverage as the galleries draw it: one traverse per craft,
 *  carrying only the stops a reader can open. */

import {
	fetchObjectDetail,
	localizeLink,
	type PanoramaEntry
} from '#lib/fetch/objects/object-data.ts';
import { fetchPanoramaIndex, type PanoramaBodySummary } from '#lib/fetch/panoramas.ts';
import * as m from '#lib/paraglide/messages.js';
import { capitalize } from '#lib/search/format.ts';

export interface Traverse {
	mission: string;
	/** The name of the mission's page, or of the craft where the mission has
	 *  none or `KEEPS_OWN_PANORAMAS` holds it, else the slug the pipeline minted. */
	name: string;
	/** In the order the bundle publishes them, which is time order. */
	entries: PanoramaEntry[];
}

/**
 * The traverses of one body. `entries` must hold only the stops a reader can
 * open, so callers filter with `isViewable` first. `name` gives the craft
 * behind a mission.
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

/** Craft that readers know by their own name, on a mission with another craft.
 *  Their panoramas are theirs and not the mission's: Huygens. */
export const KEEPS_OWN_PANORAMAS: ReadonlySet<string> = new Set(['probe-89915392']);

/** What to call each of a body's traverses, by mission. The index points at the
 *  craft, and the craft's page at its mission. */
export async function traverseCrewNames(
	summary: PanoramaBodySummary | undefined
): Promise<Map<string, string>> {
	const pairs = await Promise.all(
		(summary?.missions ?? [])
			.filter((mm) => !!mm.probe)
			.map(async (mm) => [mm.mission, await probeName(mm.probe as string)] as const)
	);
	return new Map(pairs.filter((p): p is readonly [string, string] => !!p[1]));
}

/** The craft behind one traverse, for a page that shows one panorama: one
 *  craft's page, not every craft on the body. Undefined where the index links
 *  none. */
export async function crewName(bodyId: string, mission: string): Promise<string | undefined> {
	const body = await fetchPanoramaIndex().then(
		(bodies) => bodies.find((b) => b.id === bodyId),
		() => undefined
	);
	const probe = body?.missions.find((mm) => mm.mission === mission)?.probe;
	return probe ? probeName(probe) : undefined;
}

async function probeName(probe: string): Promise<string | undefined> {
	const detail = await fetchObjectDetail(probe).catch(() => null);
	const mission = detail?.global?.mission ?? detail?.global?.part_of_mission;
	if (mission && !KEEPS_OWN_PANORAMAS.has(probe))
		return localizeLink(mission, detail?.localized).name;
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
		const names = await traverseCrewNames(summary);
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
