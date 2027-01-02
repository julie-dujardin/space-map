/// <reference lib="webworker" />

/*
 * Height tiles off the main thread.
 *
 * A tile is a megapixel to read out of a canvas, and a window of the relief
 * chain takes sixteen: this worker fetches and decodes them, and gives the
 * bytes back. It also builds the terrain grid: it keeps the few tiles that
 * the grid's vertices read, so those megabytes never reach the main thread.
 */

import { TileRefused, fetchTile } from '#lib/fetch/tile-fetch.ts';
import { tilePath } from '#lib/fetch/tile-path.ts';
import { type GridAxis, buildGridArrays } from '#lib/scene/lod/terrain-grid.ts';
import {
	CHART_FOLDER,
	type Chart,
	type PatchRange,
	patchOfTile
} from '#lib/scene/lod/tile-window.ts';
import { gridHeights, gridTiles, tileOfKey } from './grid-heights';
import { heightValues, packHeightBytes, packHeightValues, packKnownHeights } from './heights';

export interface TileRequest {
	type: 'tile';
	id: number;
	url: string;
	/** The answer keeps the part of a step that a tile of a patch states. */
	fine: boolean;
	/** The pyramid has unmapped ground. */
	nulls: boolean;
}

/** A patch as the grid needs it: where its tiles are, and their cache token. */
export interface GridPatch extends PatchRange {
	version: string;
}

export interface GridRequest {
	type: 'grid';
	id: number;
	/** Folder of the pyramid, as a full URL, and its cache token. */
	root: string;
	version: string;
	/** Finest level of the pyramid itself, and its patches past that. */
	maxLevel: number;
	patches: GridPatch[];
	tileSize: number;
	/** A vertex is `biasKm + scaleKm · value / 65535` above the sphere. */
	scaleKm: number;
	biasKm: number;
	/** Where a vertex on unmapped ground is above the sphere, for a pyramid
	 *  that has some. */
	nullKm?: number;
	/** Radius of the sphere in the mesh's units, and those units per km. */
	radius: number;
	unitsPerKm: number;
	rows: GridAxis;
	columns: GridAxis;
}

export interface AbortRequest {
	type: 'abort';
	id: number;
}

export type ReliefRequest = TileRequest | GridRequest | AbortRequest;

export interface TileResponse {
	type: 'tile';
	id: number;
	size: number;
	/** South row first: two bytes per pixel, or one number when `fine`. Unmapped
	 *  ground is NaN in the numbers, and the bytes have a third for it: see
	 *  `packKnownHeights`. */
	heights: Uint8Array | Float32Array;
}

export interface GridResponse {
	type: 'grid';
	id: number;
	positions: Float32Array;
	normals: Float32Array;
	uvs: Float32Array;
	indices: Uint32Array;
	/** Height of each vertex above the sphere, row by row. */
	riseKm: Float32Array;
	/** Tiles did not come that the host may still give: the grid has coarser
	 *  heights there. */
	partial: boolean;
}

export interface FailedResponse {
	type: 'failed';
	id: number;
	/** What the host answered, where that is why. */
	status?: number;
}

export type ReliefResponse = TileResponse | GridResponse | FailedResponse;

/** Tile fetches the grid has in flight at once. */
const GRID_FETCHES = 6;

/** Most time that one of them may take, so a host that hangs does not hold
 *  the grid back. */
const GRID_FETCH_TIMEOUT_MS = 60_000;

const post = self as unknown as Worker;
const inflight = new Map<number, AbortController>();

let canvas: OffscreenCanvas | undefined;

/** The pixels of the tile at `url`, north row first. */
async function decodeTile(
	url: string,
	signal: AbortSignal
): Promise<{ rgba: Uint8ClampedArray; size: number }> {
	const response = await fetchTile(url, signal);
	// The bytes are heights: nothing may convert them on the way.
	const bitmap = await createImageBitmap(await response.blob(), {
		premultiplyAlpha: 'none',
		colorSpaceConversion: 'none'
	});
	const size = bitmap.width;
	if (canvas?.width !== size) canvas = new OffscreenCanvas(size, size);
	const context = canvas.getContext('2d', { willReadFrequently: true });
	if (!context) throw new Error('no 2d canvas in this worker');
	context.globalCompositeOperation = 'copy';
	context.drawImage(bitmap, 0, 0);
	bitmap.close();
	return { rgba: context.getImageData(0, 0, size, size).data, size };
}

async function sendTile(request: TileRequest, signal: AbortSignal): Promise<void> {
	const { rgba, size } = await decodeTile(request.url, signal);
	const { fine, nulls } = request;
	const packBytes = nulls ? packKnownHeights : packHeightBytes;
	const heights = fine ? packHeightValues(rgba, size, nulls) : packBytes(rgba, size);
	post.postMessage({ type: 'tile', id: request.id, size, heights } satisfies TileResponse, [
		heights.buffer
	]);
}

/** The tiles of the last grid, by key, for the pyramid at `gridRoot`. The
 *  next grid is mostly on the same ones. */
const gridCache = new Map<number, Uint16Array | Float32Array>();
let gridRoot = '';

async function sendGrid(request: GridRequest, signal: AbortSignal): Promise<void> {
	const { rows, columns, tileSize, maxLevel, patches, scaleKm, biasKm, nullKm } = request;
	const nullValue = nullKm === undefined ? undefined : ((nullKm - biasKm) / scaleKm) * 65535;
	const versions = [request.version, ...patches.map((patch) => patch.version)];
	const root = `${request.root}?${versions.join()}`;
	if (root !== gridRoot) gridCache.clear();
	gridRoot = root;

	// Past the pyramid's finest level, only the tiles of a patch exist.
	const patchOf = (chart: Chart, level: number, x: number, y: number) =>
		patchOfTile(patches, chart, level, x, y);
	const needed = gridTiles(
		rows,
		columns,
		tileSize,
		maxLevel,
		(chart, level, x, y) => patchOf(chart, level, x, y) !== undefined
	);
	const queue = [...needed].filter((key) => !gridCache.has(key));
	let partial = false;
	const fetchNext = async (): Promise<void> => {
		for (let key = queue.pop(); key !== undefined; key = queue.pop()) {
			const { chart, level, x, y } = tileOfKey(key);
			const fine = level > maxLevel;
			const version = fine ? patchOf(chart, level, x, y)?.version : request.version;
			const url = `${request.root}${tilePath(CHART_FOLDER[chart], level, x, y)}?v=${version}`;
			// Safari has `AbortSignal.any` only from 17.4.
			const limit = new AbortController();
			const stop = () => limit.abort();
			const timer = setTimeout(stop, GRID_FETCH_TIMEOUT_MS);
			signal.addEventListener('abort', stop);
			try {
				const { rgba, size } = await decodeTile(url, limit.signal);
				gridCache.set(key, heightValues(rgba, size, fine, nullValue));
			} catch (err) {
				if (signal.aborted) return;
				// Its vertices take the level below.
				if (!(err instanceof TileRefused)) partial = true;
			} finally {
				clearTimeout(timer);
				signal.removeEventListener('abort', stop);
			}
		}
	};
	await Promise.all(Array.from({ length: GRID_FETCHES }, fetchNext));
	signal.throwIfAborted();

	const riseKm = gridHeights(rows, columns, (key) => gridCache.get(key), tileSize, scaleKm, biasKm);
	for (const key of [...gridCache.keys()]) if (!needed.has(key)) gridCache.delete(key);
	if (!riseKm) throw new Error('no height tiles for the grid');

	const grid = buildGridArrays(request.radius, rows.at, columns.at, riseKm, request.unitsPerKm);
	// The index array is a view of a longer buffer.
	const indices = grid.indices.slice();
	post.postMessage(
		{ type: 'grid', id: request.id, ...grid, indices, riseKm, partial } satisfies GridResponse,
		[grid.positions.buffer, grid.normals.buffer, grid.uvs.buffer, indices.buffer, riseKm.buffer]
	);
}

async function answer(request: TileRequest | GridRequest): Promise<void> {
	const abort = new AbortController();
	inflight.set(request.id, abort);
	try {
		if (request.type === 'tile') await sendTile(request, abort.signal);
		else await sendGrid(request, abort.signal);
	} catch (err) {
		const status = err instanceof TileRefused ? err.status : undefined;
		post.postMessage({ type: 'failed', id: request.id, status } satisfies FailedResponse);
	} finally {
		inflight.delete(request.id);
	}
}

self.onmessage = (ev: MessageEvent<ReliefRequest>) => {
	const msg = ev.data;
	if (msg.type === 'abort') inflight.get(msg.id)?.abort();
	else void answer(msg);
};
