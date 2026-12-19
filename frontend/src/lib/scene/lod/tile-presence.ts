/**
 * Which tiles a sparse pyramid has (docs/export-format/tiles.md, *Sparse
 * pyramids*). Such a pyramid leaves out the tiles of open ocean, and the
 * renderer draws its `ocean` colour in their place. Its `presence.bin` lists
 * the tiles of `max_level`; a coarser tile exists when one under it does.
 */

import { tileRoot } from '#lib/fetch/data-base.ts';
import type { TilesBlock } from '#lib/scene/types.ts';
import { CHART_FOLDER, type Chart, MAP, chartColumns, chartRows } from './tile-window';

export interface Presence {
	/** Whether tile `(x, y)` of `level` exists. Past `max_level` only patches
	 *  have tiles, which this list does not cover: those count as present. */
	has(level: number, x: number, y: number): boolean;
}

/** The presence list of one chart of one frame. `settled` is undefined while it
 *  loads and null when it could not be read. */
export interface PresenceLoad {
	promise: Promise<Presence>;
	settled?: Presence | null;
}

const EVERY_TILE: PresenceLoad = {
	promise: Promise.resolve({ has: () => true }),
	settled: { has: () => true }
};

const loads = new Map<string, PresenceLoad>();

/** The tiles of `chart` in `frame` of `tiles`. A dense pyramid has them all. */
export function tilePresence(
	tiles: TilesBlock,
	chart: Chart,
	frame: number | string | undefined
): PresenceLoad {
	if (!tiles.ocean) return EVERY_TILE;
	const cap = CHART_FOLDER[chart] ? `${CHART_FOLDER[chart]}/` : '';
	const url = `${tileRoot(tiles, frame)}${cap}presence.bin?v=${tiles.version}`;
	let load = loads.get(url);
	if (!load) {
		const entry: PresenceLoad = {
			promise: readPresence(url, chart, tiles.max_level).then(
				(presence) => (entry.settled = presence),
				(err) => {
					entry.settled = null;
					throw err;
				}
			)
		};
		// Awaited by its callers; the rejection is theirs to see.
		entry.promise.catch(() => {});
		loads.set(url, entry);
		load = entry;
	}
	return load;
}

async function readPresence(url: string, chart: Chart, maxLevel: number): Promise<Presence> {
	const response = await fetch(url);
	if (!response.ok || !response.body) throw new Error(`presence ${response.status}`);
	const inflated = response.body.pipeThrough(new DecompressionStream('deflate'));
	return presenceFromBits(
		new Uint8Array(await new Response(inflated).arrayBuffer()),
		chart,
		maxLevel
	);
}

/** The presence of the packed bits of `presence.bin`: tile `(x, y)` of
 *  `maxLevel` is bit `y·columns + x`, from the high bit of each byte. */
export function presenceFromBits(bits: Uint8Array, chart: Chart, maxLevel: number): Presence {
	const first = chart === MAP ? 0 : 1;
	const levels: Uint8Array[] = [];
	const columns = chartColumns(chart, maxLevel);
	const finest = new Uint8Array(columns * chartRows(chart, maxLevel));
	for (let i = 0; i < finest.length; i++) finest[i] = (bits[i >> 3] >> (7 - (i & 7))) & 1;
	levels[maxLevel] = finest;
	for (let level = maxLevel - 1; level >= first; level--) {
		const below = levels[level + 1];
		const wide = chartColumns(chart, level + 1);
		const cols = chartColumns(chart, level);
		const cells = new Uint8Array(cols * chartRows(chart, level));
		for (let i = 0; i < cells.length; i++) {
			const at = 2 * Math.floor(i / cols) * wide + 2 * (i % cols);
			cells[i] = below[at] | below[at + 1] | below[at + wide] | below[at + wide + 1];
		}
		levels[level] = cells;
	}
	return {
		has(level, x, y) {
			if (level > maxLevel) return true;
			const cells = levels[level];
			const cols = chartColumns(chart, level);
			if (!cells || x < 0 || y < 0 || x >= cols || y >= chartRows(chart, level)) return false;
			return cells[y * cols + x] === 1;
		}
	};
}
