import { EXTRASOLAR_PREFIX, extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import {
	extrasolarLookup,
	type ExtrasolarLookup,
	type ExtrasolarLookupResult
} from '#lib/fetch/extrasolar/lookup.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { makeStarBody } from '#lib/scene/focus/star-focus.ts';
import { homeGalaxyId } from '#lib/fetch/extrasolar/galaxies.ts';

/**
 * Look up the extrasolar object `objectId` (`x-<id>`) in `lookup`, the page's
 * by default, and keep its body in the scene, also under the alias that named
 * it. Resolves with what the lookup found: an alias resolves with its live
 * object's answer.
 */
export async function ensureExtrasolarBody(
	ctx: ContextManager,
	objectId: string,
	lookup: Pick<ExtrasolarLookup, 'lookup' | 'live'> = extrasolarLookup
): Promise<ExtrasolarLookupResult> {
	const text = objectId.slice(EXTRASOLAR_PREFIX.length);
	const [first, home] = await Promise.all([lookup.lookup(text), homeGalaxyId()]);
	const result = first.kind === 'alias' ? await lookup.live(text) : first;
	if (result.kind === 'live') {
		// No await from here to the add, or two asks at once make two bodies.
		const held = ctx.getBody(extrasolarObjectId(result.record.id));
		const body = held?.extrasolar ? held : makeStarBody(result.record, home);
		ctx.bodies.addExtrasolar(body, first.kind === 'alias' ? [objectId] : []);
	}
	return result;
}
