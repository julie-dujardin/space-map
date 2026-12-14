/** The ladder of places that hold the Sun: the Sun, its galaxy, that galaxy's
 *  group, and on up the tree of places. Zooming out, a rung's halo and name
 *  leave as the halo of the rung above appears, as a moon's do into its
 *  planet's. */

import { SUN_ID } from '#lib/constants.ts';
import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { extrasolarLookup } from '#lib/fetch/extrasolar/lookup.ts';
import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
import { getLocale } from '#lib/host.ts';
import { ensureExtrasolarBody } from '#lib/scene/setup/extrasolar.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';

/**
 * Load the places above the Sun, keep them past the LRU, and give a galaxy
 * with no diameter of its own its isophotal one. Resolves with the ladder
 * from the bottom up, the Sun first: up to the first place that does not
 * load, and a place whose size does not load stays without one.
 */
export async function loadSunLadder(ctx: ContextManager): Promise<string[]> {
	const ids: string[] = [];
	try {
		let next = await extrasolarLookup.homeGalaxy();
		while (next !== null) {
			const found = await ensureExtrasolarBody(ctx, extrasolarObjectId(next));
			if (found.kind !== 'live') break;
			const id = extrasolarObjectId(found.record.id);
			if (ids.includes(id)) break;
			ids.push(id);
			ctx.bodies.pinExtrasolarFor('ladder', [...ids]);
			next = found.record.metadata.parent;
		}
	} catch (e) {
		console.warn('[ladder] a place above the Sun did not load:', e);
	}
	await Promise.all(ids.map((id) => sizeFromFacts(ctx, id)));
	return [SUN_ID, ...ids];
}

/** The Milky Way's row has no diameter: it is an angle seen from the Sun.
 *  Its object entry gives the isophotal one, face-on. */
async function sizeFromFacts(ctx: ContextManager, id: string): Promise<void> {
	const anchor = ctx.getBody(id)?.extrasolar;
	if (!anchor || anchor.placeRadiusPc !== undefined) return;
	try {
		const { global } = await fetchObjectDetail(id, true, getLocale(), true);
		const diameter = global?.facts?.isophotal_diameter?.value;
		if (diameter) anchor.placeRadiusPc = diameter / 2;
	} catch (e) {
		console.warn(`[ladder] no size for ${id}:`, e);
	}
}
