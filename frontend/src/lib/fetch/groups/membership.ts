/**
 * Earth-sat membership inverted index: one file per zone, `{slug: [id, ...]}`.
 * Static across snapshots — keyed by stable object id — so the file is
 * cache-forever and shared across every visit to a /g/<slug> page.
 */

import { versionedUrl } from '#lib/fetch/data-base.ts';
import { fetchWithTimeout } from '#lib/fetch/fetch-timeout.ts';
import { memoizedGzJson } from '#lib/fetch/gz.ts';
import { CAT_ROCKETS, LAUNCH_VEHICLE_SLUG_PREFIX } from '#lib/fetch/groups/registry.ts';
import { fetchMetadata } from '#lib/fetch/metadata.ts';

export type EarthMembership = Record<string, string[]>;

export const fetchEarthMembership = memoizedGzJson<EarthMembership>(
	async () => {
		// The version token comes from metadata; a group page can ask before
		// any other fetch has awaited it.
		await fetchMetadata();
		return versionedUrl('/v1/membership/earth.json.gz', 'membership');
	},
	{
		// A group page waits on it before its scene loads.
		fetcher: fetchWithTimeout,
		// No file ⇒ no members, not an error: the export may predate the index.
		onMissing: () => ({}),
		error: (res) => `fetchEarthMembership: ${res.status} ${res.statusText}`
	}
);

/** Resolve a slug to the set of member object ids (empty set if unknown). The
 *  Rockets page has the spent stages of every rocket. */
export async function fetchEarthGroupMembers(slug: string): Promise<Set<string>> {
	const m = await fetchEarthMembership();
	if (slug === CAT_ROCKETS) {
		const rockets = Object.keys(m).filter((s) => s.startsWith(LAUNCH_VEHICLE_SLUG_PREFIX));
		return new Set(rockets.flatMap((s) => m[s]));
	}
	return new Set(m[slug] ?? []);
}
