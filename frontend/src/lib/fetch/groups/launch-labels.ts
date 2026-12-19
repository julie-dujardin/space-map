/**
 * The launch ranges, the places in them and their pads, as the labels Earth's
 * surface shows. One flat list for the three: a label says what ground it
 * covers, and the zoom decides which of them fit.
 */

import { dataBase } from '#lib/fetch/data-base.ts';
import { fetchWithTimeout } from '#lib/fetch/fetch-timeout.ts';
import { memoizedGzJson } from '#lib/fetch/gz.ts';

export interface LaunchLabel {
	/** The collection of the range, `site-…`: the page of all three. */
	slug: string;
	name: string;
	/** The name by language, where it differs. A pad has its code in all. */
	names?: Record<string, string>;
	/** Midpoint of the ground it names, degrees. */
	lat: number;
	lon: number;
	/** Extent of that ground. */
	diameter_m: number;
}

/** The extent the export gives every pad. */
export const PAD_DIAMETER_M = 2_000;

const loadFile = memoizedGzJson<LaunchLabel[]>(
	() => `${dataBase()}/v1/groups/__launch_labels__.json.gz`,
	// The opening of a site page waits for it.
	{ fetcher: fetchWithTimeout, error: (res) => `Failed to fetch launch labels: ${res.status}` }
);

/** Every label, a range before what it holds. Empty when they do not load. */
export async function fetchLaunchLabels(): Promise<LaunchLabel[]> {
	try {
		return await loadFile();
	} catch (e) {
		console.warn('[launch] no launch sites on the map:', e);
		return [];
	}
}

/** The label of a whole range, or null for one with no place on the ground. */
export async function fetchLaunchRange(slug: string): Promise<LaunchLabel | null> {
	return (await fetchLaunchLabels()).find((l) => l.slug === slug) ?? null;
}
