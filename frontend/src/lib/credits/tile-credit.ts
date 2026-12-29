import { tilesBase } from '#lib/fetch/data-base.ts';
import { textureAllowed } from '#lib/host.ts';
import type { CreditFields } from './imagery-layers';

/** The patches of a pyramid that are on screen. */
export interface SiteTiles {
	pyramid: CreditFields;
	patches: readonly (CreditFields & {
		id: string;
		structures?: { credits: CreditFields[] };
	})[];
}

/** The works of those patches and of what stands on them, but for the work
 *  that the pyramid itself shows. */
export function siteCredits({ pyramid, patches }: SiteTiles): CreditFields[] {
	const works = patches.flatMap((patch) => [patch, ...(patch.structures?.credits ?? [])]);
	return oneBySource(works.filter((work) => work.source !== pyramid.source));
}

/** A surface map with the credit of its tile pyramid and of the pyramid's patches. */
export type TiledMap = CreditFields & {
	tiles?: CreditFields & {
		patches?: (CreditFields & { structures?: { credits: CreditFields[] } })[];
	};
};

/**
 * The credit of a map's tile pyramid, where this host draws tiles and the
 * pyramid holds another work than the map. Both are then on screen: the map
 * from afar, the tiles up close.
 */
export function tileCredit(map: TiledMap): CreditFields | undefined {
	const tiles = map.tiles;
	if (!tiles || tilesBase() === '' || !textureAllowed(tiles.distribution)) return undefined;
	const same = tiles.source === map.source && tiles.attribution === map.attribution;
	return same ? undefined : tiles;
}

/**
 * The credits of the patches of a map's tile pyramid, where this host draws
 * tiles: each is a regional mosaic of its own, on screen over its own ground.
 * Mosaics of one source are credited once.
 */
export function patchCredits(map: TiledMap): CreditFields[] {
	return oneBySource(patchesDrawn(map));
}

/** The patches of a map that this host draws. */
function patchesDrawn({ tiles }: TiledMap) {
	if (!tiles?.patches || tilesBase() === '' || !textureAllowed(tiles.distribution)) return [];
	return tiles.patches;
}

/** The credits of the buildings and trees that stand on those patches, but for
 *  the works that the patches themselves show. */
export function structureCredits(map: TiledMap): CreditFields[] {
	const patches = patchesDrawn(map);
	const shown = new Set(patches.map((patch) => patch.source));
	const standing = patches.flatMap(({ structures }) => structures?.credits ?? []);
	return oneBySource(standing.filter((work) => !shown.has(work.source)));
}

function oneBySource(works: CreditFields[]): CreditFields[] {
	// The first stands: a site's photo states more than its line among the structures.
	const found = new Map<string, CreditFields>();
	for (const work of works) if (!found.has(work.source)) found.set(work.source, work);
	return [...found.values()];
}
