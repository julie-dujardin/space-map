/**
 * Which mesh tiles of a site draw: pure geometry, kept apart from the meshes so
 * it can be tested. The tiles are on the grid of the map's photo tiles, and a
 * tile holds all that its children hold, with less detail.
 */

import type { TilePatch } from '#lib/scene/types.ts';
import { MAP, chartColumns, chartRows } from './tile-window.ts';

export type SitePatch = TilePatch & Required<Pick<TilePatch, 'structures'>>;

/** A site's `site.json`. */
export interface SiteFile {
	/** Origin of the tiles: metres, x east, y up, z south. */
	lat: number;
	lon: number;
	/** Coarsest level. */
	top: number;
	/** Per level: metres by which its shapes are off. */
	error: Record<string, number>;
	/** By `level/x/y`. One without triangles has no file. */
	tiles: Record<string, { triangles: number; box: number[] }>;
}

export interface StructureTile {
	key: string;
	level: number;
	x: number;
	y: number;
	error: number;
	triangles: number;
	/** Least corner, then greatest. */
	box: number[];
	children: StructureTile[];
}

/** Error on the screen under which a tile is fine enough, in device pixels. */
const ERROR_PX = 2.5;

/** Weight of the error of a tile outside the frame: a turn of the camera then
 *  starts from a coarse picture, and the budget goes to what shows. */
const UNSEEN = 0.25;

const hasStructures = (patch: TilePatch): patch is SitePatch => patch.structures !== undefined;

/** The patch, of those with structures, whose middle is nearest to the place
 *  `(x, y)` of the map, and how far that is in turns of the globe. */
export function nearestSite(
	patches: readonly TilePatch[] | undefined,
	{ x, y }: { x: number; y: number }
): { patch: SitePatch; turns: number } | undefined {
	let nearest: { patch: SitePatch; turns: number } | undefined;
	for (const patch of patches ?? []) {
		// The tiles are on the grid of the map, which the caps do not share.
		if (!hasStructures(patch) || patch.cap) continue;
		const { max_level } = patch;
		const east = (patch.x[0] + patch.x[1] + 1) / 2 / chartColumns(MAP, max_level) - x;
		const south = (patch.y[0] + patch.y[1] + 1) / 2 / chartRows(MAP, max_level) - y;
		const turns = Math.hypot((east - Math.round(east)) * Math.sin(y * Math.PI), south / 2);
		if (!nearest || turns < nearest.turns) nearest = { patch, turns };
	}
	return nearest;
}

/** The tiles of the coarsest level, with those under them. */
export function structureRoots(site: SiteFile): StructureTile[] {
	const all = new Map<string, StructureTile>();
	for (const [key, { triangles, box }] of Object.entries(site.tiles)) {
		const [level, x, y] = key.split('/').map(Number);
		all.set(key, { key, level, x, y, error: site.error[level], triangles, box, children: [] });
	}
	const roots: StructureTile[] = [];
	for (const tile of all.values()) {
		if (tile.level === site.top) roots.push(tile);
		else all.get(`${tile.level - 1}/${tile.x >> 1}/${tile.y >> 1}`)?.children.push(tile);
	}
	return roots;
}

/** Metres from `eye` to `box`, 0 inside it. */
export function distanceTo(box: number[], eye: { x: number; y: number; z: number }): number {
	const off = (at: number, k: number) => Math.max(box[k] - at, at - box[k + 3], 0);
	return Math.hypot(off(eye.x, 0), off(eye.y, 1), off(eye.z, 2));
}

/**
 * The tiles to have for a camera at `eye`, in the site's metres: `cut` is the
 * set to draw, `want` that and all above it, coarsest first, to load. The
 * tiles whose error looks largest split first, as long as `budget` triangles
 * hold them. `projScale` is the pixels of a metre seen from a metre away, and
 * `seen` whether a box is in the frame.
 */
export function planStructures(
	roots: StructureTile[],
	eye: { x: number; y: number; z: number },
	projScale: number,
	budget: number,
	seen: (box: number[]) => boolean
): { cut: Set<StructureTile>; want: StructureTile[] } {
	const pixels = (tile: StructureTile, metres: number) =>
		(metres * projScale) / Math.max(distanceTo(tile.box, eye), 1);
	const cut = new Set<StructureTile>();
	const want: StructureTile[] = [];
	const open: { tile: StructureTile; px: number }[] = [];
	let triangles = 0;
	const add = (tile: StructureTile) => {
		cut.add(tile);
		want.push(tile);
		triangles += tile.triangles;
		if (!tile.children.length) return;
		const px = pixels(tile, tile.error) * (seen(tile.box) ? 1 : UNSEEN);
		if (px > ERROR_PX) open.push({ tile, px });
	};
	for (const root of roots) {
		if (pixels(root, root.box[4] - root.box[1]) > ERROR_PX) add(root);
	}
	while (open.length) {
		let most = 0;
		for (let i = 1; i < open.length; i++) if (open[i].px > open[most].px) most = i;
		const [{ tile }] = open.splice(most, 1);
		const more = tile.children.reduce((sum, child) => sum + child.triangles, -tile.triangles);
		if (triangles + more > budget) continue;
		cut.delete(tile);
		triangles -= tile.triangles;
		for (const child of tile.children) add(child);
	}
	want.sort((a, b) => a.level - b.level);
	return { cut, want };
}

/**
 * What draws of a cut while some of its tiles still load: a tile stands in for
 * those under it until they are all in, and they for it when it comes back.
 */
export function drawnTiles(
	roots: Iterable<StructureTile>,
	cut: Set<StructureTile>,
	loaded: (tile: StructureTile) => boolean
): StructureTile[] {
	const resolve = (tile: StructureTile): { tiles: StructureTile[]; whole: boolean } => {
		if (cut.has(tile) && loaded(tile)) return { tiles: [tile], whole: true };
		const parts = tile.children.map(resolve);
		if (parts.length && parts.every((part) => part.whole)) {
			return { tiles: parts.flatMap((part) => part.tiles), whole: true };
		}
		// One that holds nothing cannot stand in for what is under it.
		const standsIn = tile.triangles || !parts.length;
		if (standsIn && loaded(tile)) return { tiles: [tile], whole: true };
		return { tiles: parts.flatMap((part) => part.tiles), whole: false };
	};
	return [...roots].flatMap((root) => resolve(root).tiles);
}
