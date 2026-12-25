/** The surface panoramas of a probe, or of a mission's craft: the traverse it
 *  drove, taken from the body it drove on. */

import { fetchPanoramaIndex } from '#lib/fetch/panoramas.ts';
import {
	fetchObjectDetail,
	isViewable,
	type PanoramaEntry
} from '#lib/fetch/objects/object-data.ts';
import { meanRadiusKm } from '#lib/fetch/objects/physical.ts';
import { panoramaHighlights } from '#lib/panorama/highlights.ts';

/** What the Surface tab shows of one traverse: enough of the traverse to draw it,
 *  and the handful of panoramas that stand for it. */
export interface Traverse {
	bodyId: string;
	bodyName: string;
	/** Mean radius of the body, kilometres; sizes the minimap's scale bar. */
	radiusKm: number;
	/** Whether the body has a map to draw the traverse on. */
	hasMap: boolean;
	/** The mission's panoramas in time order — the whole ground track. */
	entries: PanoramaEntry[];
	/** The ones the panel pictures. */
	highlights: PanoramaEntry[];
}

/** How many panoramas the tab pictures. Past this the strip stops being a
 *  selection and becomes the traverse, which the viewer's timeline already is. */
export const HIGHLIGHT_LIMIT = 20;

export interface TraverseStateDeps {
	/** The probe this page is, or the craft of the mission it is; empty where
	 *  the page is anything else. */
	probeIds: () => readonly string[];
}

export class TraverseState {
	traverse = $state<Traverse | null>(null);
	/** True while the page's traverse is still unknown, so the tab can hold
	 *  its place rather than appear once the index answers. */
	loading = $state(false);

	constructor(d: TraverseStateDeps) {
		$effect(() => {
			const probeIds = d.probeIds();
			this.traverse = null;
			if (!probeIds.length) {
				this.loading = false;
				return;
			}
			this.loading = true;
			let stale = false;
			void load(probeIds)
				.catch((err) => {
					console.warn(`[traverse] failed to load ${probeIds.join(', ')}:`, err);
					return null;
				})
				.then((traverse) => {
					if (stale) return;
					this.traverse = traverse;
					this.loading = false;
				});
			return () => {
				stale = true;
			};
		});
	}
}

async function load(probeIds: readonly string[]): Promise<Traverse | null> {
	const index = await fetchPanoramaIndex();
	for (const body of index) {
		const mission = body.missions.find((m) => m.probe && probeIds.includes(m.probe))?.mission;
		if (!mission) continue;
		const detail = await fetchObjectDetail(body.id);
		const global = detail.global;
		const entries = global?.panoramas?.filter((e) => e.mission === mission && isViewable(e)) ?? [];
		if (!entries.length) return null;
		return {
			bodyId: body.id,
			bodyName: detail.localized?.name ?? global?.name ?? body.id,
			radiusKm: (global && meanRadiusKm(global)) ?? 0,
			hasMap: !!global?.map_texture_available,
			entries,
			highlights: panoramaHighlights(entries, HIGHLIGHT_LIMIT)
		};
	}
	return null;
}
