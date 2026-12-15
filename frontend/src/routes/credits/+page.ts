/**
 * Credits page data loader. No Three.js / ContextManager imports on purpose —
 * this route stays a plain static page (crawlable, shareable), independent of the 3D map.
 */

import { dataBase } from '#lib/fetch/data-base.ts';
import type { Credits } from '#lib/credits/credits-payload.ts';
import { fetchAboutData, type ObjectKind } from '#lib/about/data-payload.ts';

// No SEO value, and its loader fetches `/data` (which collides with the
// [type]/[id] route under SSR), so this stays client-rendered.
export const ssr = false;

// The payload is handed over unresolved: the page draws its frame the moment
// the row is clicked and fills in when the JSON lands.
export const load = ({
	fetch
}: {
	fetch: typeof globalThis.fetch;
}): { credits: Promise<Credits>; objects: Promise<ObjectKind[]> } => {
	const credits = (async () => {
		const res = await fetch(`${dataBase()}/v1/credits.json`);
		if (!res.ok) throw new Error(`Failed to load credits.json: ${res.status}`);
		return (await res.json()) as Credits;
	})();
	// The counts of the data page: the list draws without them.
	const objects = fetchAboutData(fetch).then((report) => report.objects);
	return { credits, objects };
};
