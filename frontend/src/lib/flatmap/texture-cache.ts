/**
 * The decoded map pictures, shared by every flat map on the page.
 *
 * A surface texture costs tens to hundreds of megabytes as pixels. A 16k-wide
 * map is half a gigabyte. The same body is often on screen more than once. A
 * gallery of traverses is a dozen maps of four bodies. One copy for each map
 * fills the memory of a phone.
 *
 * This store keeps one copy of each picture, and one copy of the readable
 * version the resampler samples. A picture stays while a map claims it.
 * Unclaimed pictures are dropped, oldest first, when they go past the budget.
 */

import { imageToRaster, type RasterImage } from './raster';
import { opaqueWebpBlob } from '#lib/fetch/webp-opaque.ts';
import { coverPixels, decodeHalf } from '#lib/scene/objects/surface/cloud-stack.ts';
import {
	loadReliefTile,
	reliefPixels,
	type ReliefColours,
	type ReliefTile
} from './relief-picture';
import { MAX_WINDOW_PIXELS } from './tile-plan';

/** The memory a picture uses, in bytes. */
function bitmapBytes(width: number, height: number): number {
	return width * height * 4;
}

/**
 * How much unclaimed picture is kept, in bytes.
 *
 * A picture a map draws is always kept, whatever its size. Only the pictures
 * no map asks for count against the budget. `deviceMemory` gives the memory of
 * the machine in gigabytes. Some browsers do not report it. A middle value is
 * used for those.
 */
function budgetBytes(): number {
	const gigabytes = (navigator as { deviceMemory?: number }).deviceMemory ?? 4;
	return Math.max(1, Math.min(gigabytes, 8)) * 24 * 1024 * 1024;
}

interface Entry<T> {
	value: T;
	bytes: number;
	claims: number;
	/** Counter of the last claim. The lowest value is dropped first. */
	used: number;
}

/** The pictures of one kind, by the key that was asked for. */
class Store<T> {
	private readonly entries = new Map<string, Entry<T>>();
	private clock = 0;

	constructor(private readonly free: (value: T) => void) {}

	/** Claim a picture that is already held. Each map that draws it holds one
	 *  claim. */
	claim(key: string): T | null {
		const entry = this.entries.get(key);
		if (!entry) return null;
		entry.claims++;
		entry.used = ++this.clock;
		return entry.value;
	}

	put(key: string, value: T, bytes: number): T {
		const existing = this.entries.get(key);
		if (existing) {
			// Two maps can decode the same picture at the same time. The store
			// keeps one copy and drops the other. They are one object when both
			// maps waited on the same decode, and that one must stay open.
			if (existing.value !== value) this.free(value);
			existing.claims++;
			existing.used = ++this.clock;
			return existing.value;
		}
		this.entries.set(key, { value, bytes, claims: 1, used: ++this.clock });
		this.evict();
		return value;
	}

	/** Give up one claim. `keep` false frees the picture at once when no map
	 *  claims it. It then does not wait in the budget. */
	release(key: string, keep = true): void {
		const entry = this.entries.get(key);
		if (!entry) return;
		entry.claims = Math.max(0, entry.claims - 1);
		if (!keep && !entry.claims) {
			this.entries.delete(key);
			this.free(entry.value);
		}
		this.evict();
	}

	/** Drop unclaimed pictures, oldest first, until they fit the budget. */
	private evict(): void {
		let unclaimed = 0;
		for (const entry of this.entries.values()) if (!entry.claims) unclaimed += entry.bytes;
		const budget = budgetBytes();
		if (unclaimed <= budget) return;
		const order = [...this.entries]
			.filter(([, entry]) => !entry.claims)
			.sort((a, b) => a[1].used - b[1].used);
		for (const [key, entry] of order) {
			if (unclaimed <= budget) return;
			this.entries.delete(key);
			this.free(entry.value);
			unclaimed -= entry.bytes;
		}
	}

	/** @internal For tests. Drops every picture, claimed or not. */
	clear(): void {
		for (const entry of this.entries.values()) this.free(entry.value);
		this.entries.clear();
	}
}

const bitmaps = new Store<ImageBitmap>((bitmap) => bitmap.close());
const rasters = new Store<RasterImage>(() => {});
interface Decode {
	work: Promise<ImageBitmap | null>;
	/** Callers that wait for the picture. */
	waiting: number;
	stop: AbortController;
}

/** The decodes in progress. A dozen maps of one body fetch it one time. */
const pending = new Map<string, Decode>();

/** The picture of `decode`, or a rejection when `signal` aborts first. The
 *  fetch stops when no caller waits for it. */
function waitUnless(key: string, decode: Decode, signal: AbortSignal): Promise<ImageBitmap | null> {
	return new Promise((resolve, reject) => {
		let settled = false;
		const leave = (): void => {
			if (settled) return;
			settled = true;
			if (--decode.waiting === 0) {
				decode.stop.abort();
				if (pending.get(key) === decode) pending.delete(key);
				// A decode that ends after the abort has no owner.
				decode.work.then(
					(bitmap) => bitmap?.close(),
					() => {}
				);
			}
			reject(signal.reason);
		};
		signal.addEventListener('abort', leave, { once: true });
		const settle = (): void => {
			settled = true;
			signal.removeEventListener('abort', leave);
		};
		decode.work.then(
			(bitmap) => {
				if (settled) return;
				settle();
				resolve(bitmap);
			},
			(e: unknown) => {
				if (settled) return;
				settle();
				reject(e);
			}
		);
	});
}

/** The key a picture is filed under. The width is part of it. A map that
 *  resamples asks for a smaller picture than one that draws it directly. A
 *  cover decode is another picture of the same file. */
export function textureKey(url: string, decodeWidth: number | null, cover = false): string {
	return `${decodeWidth ? `${url}@${decodeWidth}` : url}${cover ? '#cover' : ''}`;
}

/** How a picture is decoded. Each option makes another picture of the file. */
export interface DecodeOptions {
	/** Drop the alpha of a WebP, for a tile whose alpha holds a mask. */
	opaque?: boolean;
	/** Ends the wait of this caller, with a rejection. */
	signal?: AbortSignal;
	/** Keep the bytes of the file: no colour conversion, no premultiply. For a
	 *  picture whose channels hold data. */
	raw?: boolean;
	/** A cloud tier with heights, read as one of the older layout: white, with
	 *  the opacity in the alpha. */
	cover?: boolean;
	/** The colours of a picture that holds heights. A height map has one scale,
	 *  so its URL names the result. */
	relief?: ReliefColours;
	/** The same for a tile of a height pyramid, which has 16 bits a pixel. */
	reliefTile?: ReliefTile;
}

/**
 * Fetch and decode a picture, or claim the copy that is already decoded.
 *
 * `decodeWidth` makes the picture smaller as it is decoded. Use it for a map
 * that cannot sample more than that width. Null keeps the picture whole.
 *
 * The caller holds one claim. It must call {@link releaseBitmap} with the same
 * key when it stops drawing the picture.
 */
export async function acquireBitmap(
	url: string,
	decodeWidth: number | null,
	{ signal, ...options }: DecodeOptions = {}
): Promise<{ key: string; bitmap: ImageBitmap } | null> {
	signal?.throwIfAborted();
	const { opaque, raw, cover } = options;
	const key = `${textureKey(url, decodeWidth, cover)}${opaque ? '#opaque' : ''}${raw ? '#raw' : ''}`;
	const held = bitmaps.claim(key);
	if (held) return { key, bitmap: held };
	let decode = pending.get(key);
	if (!decode) {
		const stop = new AbortController();
		const started = {
			work: decodePicture(url, decodeWidth, options, stop.signal),
			waiting: 0,
			stop
		};
		pending.set(key, started);
		const done = (): void => {
			if (pending.get(key) === started) pending.delete(key);
		};
		started.work.then(done, done);
		decode = started;
	}
	decode.waiting++;
	const bitmap = await (signal ? waitUnless(key, decode, signal) : decode.work);
	if (!bitmap) return null;
	const kept = bitmaps.put(key, bitmap, bitmapBytes(bitmap.width, bitmap.height));
	return { key, bitmap: kept };
}

/**
 * Fetch a picture and decode it to `decodeWidth`.
 *
 * The decoder does the resize. The full-sized pixels are then never held in
 * memory. Height follows width, so the picture keeps its shape. A browser that
 * does not accept the option gives the whole picture, which also draws.
 */
async function decodePicture(
	url: string,
	decodeWidth: number | null,
	{ opaque, raw, cover, relief, reliefTile }: DecodeOptions,
	signal: AbortSignal
): Promise<ImageBitmap | null> {
	if (reliefTile) return loadReliefTile(url, reliefTile, signal);
	const response = await fetch(url, { signal });
	if (!response.ok) throw new Error(`HTTP ${response.status}`);
	if (cover) return decodeCover(await response.blob(), decodeWidth);
	const blob = opaque ? await opaqueWebpBlob(response) : await response.blob();
	const kept: ImageBitmapOptions = {
		...((raw || relief) && { colorSpaceConversion: 'none' }),
		// A height map resized without premultiply mixes in the grey of its unmapped ground.
		...(raw && { premultiplyAlpha: 'none' })
	};
	const whole = () => createImageBitmap(blob, kept);
	const resized = {
		...kept,
		resizeWidth: decodeWidth ?? undefined,
		resizeQuality: 'high'
	} as const;
	const picture = decodeWidth ? await createImageBitmap(blob, resized).catch(whole) : await whole();
	return relief ? repaint(picture, reliefPixels(relief)) : picture;
}

/** The opacity half of a stacked cloud tier, north row first, as white with
 *  the opacity in the alpha. The decoder crops and resizes it. */
async function decodeCover(blob: Blob, width: number | null): Promise<ImageBitmap> {
	return repaint(await decodeHalf(blob, false, { width }), coverPixels);
}

/** A picture of data with its pixels changed by `paint`, in strips through a
 *  canvas of at most {@link MAX_WINDOW_PIXELS}. Closes `grey`. */
async function repaint(
	grey: ImageBitmap,
	paint: (pixels: Uint8ClampedArray, width: number, height: number, top: number) => void
): Promise<ImageBitmap> {
	const { width: w, height: h } = grey;
	let image: ImageData;
	try {
		image = new ImageData(w, h);
		const rows = Math.max(1, Math.floor(MAX_WINDOW_PIXELS / w));
		const canvas = document.createElement('canvas');
		canvas.width = w;
		canvas.height = Math.min(rows, h);
		const ctx = canvas.getContext('2d', { willReadFrequently: true });
		if (!ctx) throw new Error('no 2D context');
		ctx.globalCompositeOperation = 'copy';
		for (let y = 0; y < h; y += rows) {
			const strip = Math.min(rows, h - y);
			ctx.drawImage(grey, 0, y, w, strip, 0, 0, w, strip);
			const pixels = ctx.getImageData(0, 0, w, strip).data;
			paint(pixels, w, h, y);
			image.data.set(pixels, y * w * 4);
			// Let the frames between the strips draw.
			await new Promise((resolve) => setTimeout(resolve));
		}
		canvas.width = canvas.height = 0;
	} finally {
		grey.close();
	}
	return createImageBitmap(image, { premultiplyAlpha: 'none' });
}

/** `keep` false is for a picture that the caller has copied and will not
 *  ask for again. */
export function releaseBitmap(key: string, keep = true): void {
	bitmaps.release(key, keep);
}

/**
 * The readable copy of a picture at a working width, made one time.
 *
 * A readback costs tens of milliseconds and as much memory as the picture. The
 * maps of one body at one width sample the same copy. The caller holds one
 * claim and must call {@link releaseRaster} with the key.
 */
export function acquireRaster(
	url: string,
	workingWidth: number,
	source: ImageBitmap
): { key: string; raster: RasterImage } | null {
	const key = textureKey(url, workingWidth);
	const held = rasters.claim(key);
	if (held) return { key, raster: held };
	const raster = imageToRaster(source, workingWidth);
	if (!raster) return null;
	return { key, raster: rasters.put(key, raster, bitmapBytes(raster.width, raster.height)) };
}

export function releaseRaster(key: string): void {
	rasters.release(key);
}

/** @internal For tests. */
export function clearTextureCache(): void {
	bitmaps.clear();
	rasters.clear();
	pending.clear();
}
