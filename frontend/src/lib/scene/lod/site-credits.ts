import { shownPatches } from '#lib/scene/objects/surface/tile-chain.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { SiteTiles } from '#lib/credits/tile-credit.ts';
import type { BodyObjects } from '#lib/scene/types.ts';

/** Per-frame, after the tiles and the buildings: credit each body with the
 *  sites whose photos, heights or buildings it draws now. */
export function updateSiteCredits(
	bodyObjects: Map<string, BodyObjects>,
	{ credits, visibility }: ContextManager
): void {
	for (const [id, bo] of bodyObjects) {
		const { surfaceTiles, tileOverlay, reliefTiles, structures } = bo;
		if (!surfaceTiles?.patches && !reliefTiles?.tiles.patches && !credits.hasSites(id)) continue;
		const drawn: SiteTiles[] = [];
		if (bo.group.visible && surfaceTiles) {
			const patches = tileOverlay ? shownPatches(tileOverlay.chain, surfaceTiles) : [];
			const built = structures?.group.children.length ? structures.patch : undefined;
			drawn.push({
				pyramid: surfaceTiles,
				patches: built && !patches.includes(built) ? [...patches, built] : patches
			});
		}
		if (bo.group.visible && reliefTiles) {
			const { chain, tiles } = reliefTiles;
			drawn.push({ pyramid: tiles, patches: shownPatches(chain, tiles) });
		}
		credits.setSites(id, visibility.resolveSystemId(bo.body) ?? id, drawn);
	}
}
