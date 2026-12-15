/** The star system of the drawer's extrasolar object, the place that holds
 *  it, and its page name where its Metadata row has none. The names of the
 *  root and the place load apart from the rest, as the breadcrumb needs only
 *  those. */

import { untrack } from 'svelte';
import { readyToRetry } from '#lib/fetch/online.ts';
import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { extrasolarLookup, type ExtrasolarRecord } from '#lib/fetch/extrasolar/lookup.ts';
import { starPageName } from '#lib/fetch/extrasolar/star-name.ts';
import { recordName } from '#lib/format/star.ts';
import { planetCatalogue } from '#lib/fetch/extrasolar/planets.ts';
import { isStarSystem, systemRoot } from '#lib/fetch/extrasolar/systems.ts';
import { CAT_PLANETARY_SYSTEMS, CAT_STAR_SYSTEMS } from '#lib/fetch/groups/registry.ts';
import type { PlacePage } from '#lib/state/breadcrumb.ts';
import { fetchPageName } from '#lib/state/page-name.ts';
import { loadStarSystem, type StarSystem } from '#lib/state/star-system.ts';

/** The IAU class of a planet: a brown dwarf makes no planetary system. */
const PLANET_CLASS = 'planet';

async function placeName(parent: number): Promise<PlacePage | null> {
	const found = await extrasolarLookup.live(parent, { data: false });
	if (found.kind !== 'live') return null;
	const [urlName, homeId] = await Promise.all([
		starPageName(found.record),
		extrasolarLookup.homeGalaxy()
	]);
	return {
		id: parent,
		name: urlName || recordName(found.record),
		urlName,
		home: homeId === parent
	};
}

/**
 * The page of the place `parent`, by its name; null where the export has no
 * live ID for it. A load that fails twice gives the place by its ID, so the
 * breadcrumb still climbs.
 */
export async function placePage(
	parent: number,
	pause: () => Promise<void> = readyToRetry
): Promise<PlacePage | null> {
	try {
		return await placeName(parent);
	} catch (e) {
		console.warn(`[places] no name for ${parent}, trying again:`, e);
	}
	await pause();
	try {
		return await placeName(parent);
	} catch (e) {
		console.warn(`[places] no name for ${parent}:`, e);
		return { id: parent, name: String(parent), urlName: '', home: false };
	}
}

export class StarSystemLoad {
	/** The root of the system, once it has a name; null at the root itself. */
	root = $state.raw<{ id: number; name: string } | null>(null);
	system = $state.raw<StarSystem | null>(null);
	/** The next place up (`parent`): a cluster, a host galaxy or a group, once
	 *  its name loads (`placePage`). A place with no page name goes by its
	 *  class, one whose load failed twice by its ID; the URL of either has no
	 *  name. Null for none, and while it loads. */
	place = $state.raw<PlacePage | null>(null);
	/** The record has a planet of its own. */
	hostsPlanets = $state(false);
	/** The page name of a record whose Metadata row has no name, once it
	 *  loads (`starPageName`); empty till then and for any other record. */
	name = $state('');

	/** The categories of the record: a star system, a planetary system, or both
	 *  for a pair that a planet circles. */
	readonly categories: string[];

	constructor(record: () => ExtrasolarRecord | null) {
		this.categories = $derived.by(() => {
			const current = record();
			if (!current) return [];
			return [
				...(isStarSystem(current) ? [CAT_STAR_SYSTEMS] : []),
				...(this.hostsPlanets ? [CAT_PLANETARY_SYSTEMS] : [])
			];
		});
		$effect(() => {
			const id = record()?.id ?? null;
			this.hostsPlanets = false;
			if (id === null) return;
			let live = true;
			planetCatalogue.hostSystem(id).then(
				(system) => {
					if (live) {
						this.hostsPlanets = !!system?.planets.some(
							(p) => p.host === id && p.class === PLANET_CLASS
						);
					}
				},
				(e: unknown) => console.warn(`[systems] no planets for ${id}:`, e)
			);
			return () => {
				live = false;
			};
		});
		$effect(() => {
			const current = record();
			this.name = '';
			if (!current || current.metadata.name) return;
			let live = true;
			starPageName(current).then(
				(name) => {
					if (live) this.name = name;
				},
				(e: unknown) => console.warn(`[stars] no name for ${current.id}:`, e)
			);
			return () => {
				live = false;
			};
		});
		$effect(() => {
			const parent = record()?.metadata.parent ?? null;
			this.place = null;
			if (parent === null) return;
			let live = true;
			void placePage(parent).then((page) => {
				if (live) this.place = page;
			});
			return () => {
				live = false;
			};
		});
		$effect(() => {
			const id = record()?.id ?? null;
			const current = untrack(record);
			this.root = null;
			this.system = null;
			const root = current && systemRoot(current);
			if (id === null || root === null) return;
			let live = true;
			if (root !== id) {
				fetchPageName({ kind: 'body', id: extrasolarObjectId(root) }).then(
					(name) => {
						if (live && name) this.root = { id: root, name };
					},
					(e: unknown) => console.warn(`[systems] no name for system ${root}:`, e)
				);
			}
			loadStarSystem(root).then(
				(system) => {
					if (live) this.system = system;
				},
				(e: unknown) => console.warn(`[systems] system ${root} did not load:`, e)
			);
			return () => {
				live = false;
			};
		});
	}
}
