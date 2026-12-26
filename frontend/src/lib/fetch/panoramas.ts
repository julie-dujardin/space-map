/**
 * What panorama coverage exists: which traverses, from
 * `/data/v1/panoramas.json`, and the ground points themselves, from the
 * body's own bundle.
 *
 * The index carries no ground points on purpose — a body's bundle already
 * holds every entry — so a reader picking a body takes the summary and one
 * picking a place takes the list.
 */

import { dataBase, versionedUrl } from './data-base';
import { fetchWithTimeout } from './fetch-timeout';
import { fetchObjectDetail, type PanoramaEntry } from './objects/object-data';

/** One traverse's coverage on a body, as `export/panoramas.py` writes it. */
export interface PanoramaMissionSummary {
	mission: string;
	/** `probe-<id>` of the craft that took the panoramas, where it is on record. */
	probe?: string;
	/** The page this traverse belongs to and is named after: `probe-<id>` or
	 *  `mission-<slug>`. Absent where neither is on record. */
	page?: string;
	count: number;
	first_time: string;
	last_time: string;
}

export interface PanoramaBodySummary {
	id: string;
	missions: PanoramaMissionSummary[];
}

/** The index is one static file that several pages want — the gallery, a
 *  world's own gallery, the drawer's traverse tab — so the first read is the
 *  one everybody gets. Dropped on failure, so a retry is a real retry. */
let index: Promise<PanoramaBodySummary[]> | null = null;

/** `fetcher` takes the `fetch` a SvelteKit `load` is handed, so the request
 *  joins the page's own load rather than starting a second one. */
export function fetchPanoramaIndex(
	fetcher: (url: string) => Promise<Response> = fetchWithTimeout
): Promise<PanoramaBodySummary[]> {
	if (index) return index;
	index = (async () => {
		const res = await fetcher(`${dataBase()}/v1/panoramas.json`);
		if (!res.ok) throw new Error(`Failed to load panoramas.json: ${res.status}`);
		const { bodies = [] } = (await res.json()) as { bodies?: PanoramaBodySummary[] };
		// An index exported before `page` has the craft in `probe`.
		for (const summary of bodies.flatMap((body) => body.missions)) {
			summary.page ??= summary.probe;
		}
		return bodies;
	})();
	index.catch(() => (index = null));
	return index;
}

/** Every panorama taken on a body, mission by mission in time order: the list
 *  the view reads when it opens, before it drops the stops it cannot show
 *  ({@link isViewable}). Empty when the body has none. */
export async function fetchPanoramas(bodyId: string): Promise<PanoramaEntry[]> {
	const detail = await fetchObjectDetail(bodyId, false);
	return detail.global?.panoramas ?? [];
}

/** The export's thumbnail of a panorama: its observed strip, 512 px wide. */
export function panoramaPreviewUrl(entry: PanoramaEntry): string {
	return versionedUrl(`/v1/panoramas/${entry.id}-preview.webp`, 'panoramas');
}
