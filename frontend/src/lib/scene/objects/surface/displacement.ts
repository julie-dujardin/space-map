import {
	type CompressedTextureMipmap,
	DataTexture,
	FloatType,
	LinearFilter,
	LinearMipmapLinearFilter,
	type MeshStandardMaterial,
	NoColorSpace,
	RedFormat,
	RGFormat,
	type Texture,
	type TextureLoader,
	UnsignedByteType,
	type WebGLRenderer
} from 'three';
import { tileUrl, tilesBase, versionedUrl } from '#lib/fetch/data-base.ts';
import { textureAllowed } from '#lib/host.ts';
import { kmToScene } from '#lib/math/units.ts';
import { loadHeightTile } from '#lib/scene/relief/client.ts';
import { attachSelfShadowToBody } from './self-shadow';
import type { BodyObjects, TextureBundleMeta, TilesBlock } from '#lib/scene/types.ts';

/**
 * Per-body displacement metadata. `scale_km`/`bias_km` map each texel to
 * `km = bias_km + scale_km * texel`. When `absolute_radius`, that value is
 * radius-from-centre, not elevation — see {@link attachDisplacementMap}.
 */
export interface DisplacementMeta extends TextureBundleMeta {
	scale_km: number;
	bias_km: number;
	absolute_radius: boolean;
	/** The km at which the globe stands on ground that nobody mapped. Present on
	 *  a map with such ground only, whose tiers have alpha 0 there. */
	null_km?: number;
}

/**
 * The stand-in for unmapped ground of a map with `null_km`, in texel value.
 * Every texture of such a map has two channels, the height and whether it was
 * measured, and this value as its `userData.nullTexel`.
 */
function nullTexelOf(meta: DisplacementMeta): number | undefined {
	return meta.null_km === undefined ? undefined : (meta.null_km - meta.bias_km) / meta.scale_km;
}

/**
 * Load a body's height map as a displacement map at true scale, shared by the
 * main scene and the lineup. Scale/bias land in the base sphere's own units
 * via `kmToLocal` (scene units/km, or `1/radiusKm` for the lineup's unit
 * sphere), so LOD geometry swaps displace correctly at every tessellation
 * level. `NoColorSpace`: linear height data, not colour.
 *
 * For `absolute_radius` grids the bias is offset by `−sphereRadius` so the
 * displaced surface lands at the true radius regardless of base sphere size
 * (these bodies skip triaxial flattening; the DEM carries the whole shape).
 */
export async function attachDisplacementMap(
	material: MeshStandardMaterial,
	dispMeta: DisplacementMeta,
	tier: string,
	textureLoader: TextureLoader,
	sphereRadius: number,
	kmToLocal: number = kmToScene(1)
): Promise<Texture | null> {
	const texture =
		dispMeta.null_km === undefined
			? await tierImage(dispMeta, tier, textureLoader)
			: await tierMap(dispMeta, tier, true);
	if (!texture) return null;
	material.displacementMap = texture;
	setDisplacementScale(material, dispMeta, sphereRadius, kmToLocal);
	material.needsUpdate = true;
	return texture;
}

async function tierImage(
	meta: DisplacementMeta,
	tier: string,
	textureLoader: TextureLoader
): Promise<Texture | null> {
	const url = displacementTierUrl(meta, tier);
	try {
		const texture = await new Promise<Texture>((resolve, reject) => {
			textureLoader.load(url, resolve, undefined, reject);
		});
		texture.colorSpace = NoColorSpace;
		return texture;
	} catch (err) {
		console.warn(`Failed to load displacement map ${url}:`, err);
		return null;
	}
}

/** Scale and bias that put a texel of `dispMeta`'s map at its true height
 *  over a sphere of `sphereRadius`. */
export function setDisplacementScale(
	material: MeshStandardMaterial,
	dispMeta: DisplacementMeta,
	sphereRadius: number,
	kmToLocal: number = kmToScene(1)
): void {
	material.displacementScale = dispMeta.scale_km * kmToLocal;
	material.displacementBias =
		dispMeta.bias_km * kmToLocal - (dispMeta.absolute_radius ? sphereRadius : 0);
}

export function displacementTierUrl(dispMeta: DisplacementMeta, tier: string): string {
	return versionedUrl(`/v1/textures/${dispMeta.id}/${tier}.webp`, 'textures');
}

export async function fetchHeightBitmap(url: string): Promise<ImageBitmap | null> {
	try {
		const response = await fetch(url);
		if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
		return await createImageBitmap(await response.blob());
	} catch (err) {
		console.warn(`Failed to decode displacement map ${url}:`, err);
		return null;
	}
}

/** ~16 MB of RGBA per getImageData call — full-size readback of a 16k map
 *  would exceed browser canvas-area caps (and block the main thread in one go). */
const STRIP_PX = 4_000_000;

/** The heights of a tier of `meta`, north row first: a byte a pixel, or two for
 *  a map with unmapped ground, the second 255 where there is a height. Read in
 *  strips with a yield between so large tiers don't freeze the frame loop.
 *  Hidden tabs skip yields: no frame to protect, and timer throttling would
 *  stretch a 16k decode to tens of minutes. */
export async function readHeightRows(
	bitmap: ImageBitmap,
	meta: DisplacementMeta
): Promise<Uint8Array | null> {
	const { width: w, height: h } = bitmap;
	const nullTexel = nullTexelOf(meta);
	const nullByte = nullTexel === undefined ? undefined : Math.round(nullTexel * 255);
	const stripH = Math.max(1, Math.floor(STRIP_PX / w));
	const canvas = document.createElement('canvas');
	canvas.width = w;
	canvas.height = Math.min(stripH, h);
	const ctx = canvas.getContext('2d', { willReadFrequently: true });
	if (!ctx) return null;
	// Clear pixels would show the strip before.
	ctx.globalCompositeOperation = 'copy';
	const channels = nullByte === undefined ? 1 : 2;
	const out = new Uint8Array(w * h * channels);
	for (let y = 0; y < h; y += stripH) {
		const hh = Math.min(stripH, h - y);
		ctx.drawImage(bitmap, 0, y, w, hh, 0, 0, w, hh);
		const px = ctx.getImageData(0, 0, w, hh).data;
		const base = y * w * channels;
		if (nullByte === undefined) {
			for (let i = 0; i < w * hh; i++) out[base + i] = px[i * 4];
		} else {
			for (let i = 0; i < w * hh; i++) {
				const known = px[i * 4 + 3] === 255;
				out[base + i * 2] = known ? px[i * 4] : nullByte;
				out[base + i * 2 + 1] = known ? 255 : 0;
			}
		}
		if (!document.hidden && y + stripH < h) await new Promise((r) => setTimeout(r));
	}
	return out;
}

/** The tier of a map made from the coarsest level of the body's height pyramid. */
export const PYRAMID_TIER = 'pyramid';

/** Bodies whose pyramid map did not load. They keep the tiers. */
const pyramidFailed = new WeakSet<BodyObjects>();

/**
 * Whether `bo` can take its whole-globe heights from its height pyramid. The
 * pyramid states 16 bits a pixel, and the tiers 8: a step of the tiers is a
 * terrace in the relief of a body with a large range, such as Vesta. The map
 * holds floats, which only some devices filter.
 */
export function pyramidHeightsServe(bo: BodyObjects, renderer: WebGLRenderer): boolean {
	const tiles = bo.displacementMeta?.tiles;
	return (
		!!tiles &&
		tiles.scale_km !== undefined &&
		tilesBase() !== '' &&
		textureAllowed(tiles.distribution) &&
		renderer.extensions.has('OES_texture_float_linear') &&
		!pyramidFailed.has(bo)
	);
}

/**
 * Swap the body's displacement map to another tier, or to `PYRAMID_TIER`, and
 * point the self-shadow at the new map.
 */
export async function swapDisplacementTier(bo: BodyObjects, tier: string): Promise<void> {
	const meta = bo.displacementMeta;
	if (!meta || !bo.mesh || bo.displacementLoading || bo.displacementTier === tier) return;
	bo.displacementLoading = true;
	try {
		const tex = tier === PYRAMID_TIER ? await pyramidMap(bo, meta) : await tierMap(meta, tier);
		if (!tex) return;
		// Unloaded while decoding — don't re-attach a texture nobody owns.
		if (!bo.mesh || !bo.displacementMap) {
			tex.dispose();
			return;
		}
		const material = bo.mesh.material as MeshStandardMaterial;
		const old = material.displacementMap;
		material.displacementMap = tex; // scale/bias unchanged — same metadata
		bo.displacementMap = tex;
		bo.displacementTier = tier;
		if (bo.selfShadow) attachSelfShadowToBody(material, tex, kmToScene(meta.scale_km));
		if (old && old !== tex) old.dispose();
	} finally {
		bo.displacementLoading = false;
	}
}

/**
 * A tier's map with the channels of `readHeightRows`: a 16k RGBA upload with
 * mips would be ~700 MB of VRAM against ~134 MB for one channel.
 */
async function tierMap(
	meta: DisplacementMeta,
	tier: string,
	mipmaps = false
): Promise<DataTexture | null> {
	const bitmap = await fetchHeightBitmap(displacementTierUrl(meta, tier));
	if (!bitmap) return null;
	const w = bitmap.width;
	const h = bitmap.height;
	const rows = await readHeightRows(bitmap, meta);
	bitmap.close();
	if (!rows) return null;
	// Flip rows in place (DataTexture buffers ignore flipY; v=1 must stay
	// north) — a second full-size buffer would double the 16k tier's 134 MB.
	const stride = rows.length / h;
	const tmp = new Uint8Array(stride);
	for (let y = 0; y < h >> 1; y++) {
		const top = rows.subarray(y * stride, (y + 1) * stride);
		const bottom = rows.subarray((h - 1 - y) * stride, (h - y) * stride);
		tmp.set(top);
		top.set(bottom);
		bottom.set(tmp);
	}
	const nullTexel = nullTexelOf(meta);
	const format = nullTexel === undefined ? RedFormat : RGFormat;
	const tex = new DataTexture(rows, w, h, format, UnsignedByteType);
	if (nullTexel !== undefined) tex.userData.nullTexel = Math.round(nullTexel * 255) / 255;
	tex.colorSpace = NoColorSpace;
	tex.magFilter = LinearFilter;
	tex.minFilter = mipmaps ? LinearMipmapLinearFilter : LinearFilter;
	tex.generateMipmaps = mipmaps;
	// Odd widths (16383, the WebP limit) break the default 4-byte row alignment.
	tex.unpackAlignment = 1;
	tex.needsUpdate = true;
	return tex;
}

async function pyramidMap(bo: BodyObjects, meta: DisplacementMeta): Promise<DataTexture | null> {
	if (!meta.tiles) return null;
	try {
		return await pyramidHeights(meta, meta.tiles);
	} catch (err) {
		console.warn(`Failed to load the height pyramid of ${meta.id}:`, err);
		pyramidFailed.add(bo);
		return null;
	}
}

/**
 * The two tiles of the pyramid's level 0 as one map, in the tiers' coding
 * (`km = bias_km + scale_km · texel`), so that every reader of the tiers
 * reads it unchanged. Its mipmaps are made here: the GPU does not make them
 * for floats on every device.
 */
async function pyramidHeights(meta: DisplacementMeta, tiles: TilesBlock): Promise<DataTexture> {
	const signal = new AbortController().signal;
	const nullTexel = nullTexelOf(meta);
	const nulls = nullTexel !== undefined;
	const halves = await Promise.all(
		[0, 1].map((x) => loadHeightTile(tileUrl(tiles, '', 0, x, 0), true, nulls, signal))
	);
	const size = halves[0].size;
	const width = 2 * size;
	const channels = nulls ? 2 : 1;
	const data = new Float32Array(width * size * channels);
	// The two codings state km in the same frame.
	const gain = (tiles.scale_km ?? 0) / 65535 / meta.scale_km;
	const offset = ((tiles.bias_km ?? 0) - meta.bias_km) / meta.scale_km;
	halves.forEach(({ heights }, x) => {
		for (let row = 0; row < size; row++) {
			const src = row * size;
			const dst = row * width + x * size;
			if (!nulls) {
				for (let i = 0; i < size; i++) data[dst + i] = heights[src + i] * gain + offset;
				continue;
			}
			for (let i = 0; i < size; i++) {
				const known = !Number.isNaN(heights[src + i]);
				data[(dst + i) * 2] = known ? heights[src + i] * gain + offset : nullTexel;
				data[(dst + i) * 2 + 1] = known ? 1 : 0;
			}
		}
	});
	const tex = new DataTexture(data, width, size, nulls ? RGFormat : RedFormat, FloatType);
	tex.userData.heightStep = gain;
	if (nulls) tex.userData.nullTexel = nullTexel;
	tex.colorSpace = NoColorSpace;
	tex.magFilter = LinearFilter;
	tex.minFilter = LinearMipmapLinearFilter;
	tex.generateMipmaps = false;
	tex.mipmaps = mipChain(data, width, size);
	tex.needsUpdate = true;
	return tex;
}

/** The map and each halving of it down to one pixel, by the mean of the
 *  pixels each one covers, channel by channel. Sides are powers of two. */
export function mipChain(
	data: Float32Array,
	width: number,
	height: number
): CompressedTextureMipmap[] {
	const channels = data.length / (width * height);
	const chain = [{ data, width, height }];
	while (width > 1 || height > 1) {
		const w = Math.max(1, width >> 1);
		const h = Math.max(1, height >> 1);
		const sx = width / w;
		const sy = height / h;
		const out = new Float32Array(w * h * channels);
		for (let y = 0; y < h; y++) {
			for (let x = 0; x < w; x++) {
				for (let c = 0; c < channels; c++) {
					let sum = 0;
					for (let dy = 0; dy < sy; dy++) {
						const row = (y * sy + dy) * width + x * sx;
						for (let dx = 0; dx < sx; dx++) sum += data[(row + dx) * channels + c];
					}
					out[(y * w + x) * channels + c] = sum / (sx * sy);
				}
			}
		}
		chain.push({ data: out, width: w, height: h });
		data = out;
		width = w;
		height = h;
	}
	return chain;
}

/**
 * Bilinear texel of the first channel of a height map at `(fx, fy)`, matching
 * the GPU's sampling: wrap S, clamp T. Bytes count 255 to the unit, floats are
 * texels as they are.
 */
export function bilinearHeightTexel(
	data: Uint8Array | Uint8ClampedArray | Float32Array,
	w: number,
	h: number,
	fx: number,
	fy: number
): number {
	const x0 = Math.floor(fx);
	const y0 = Math.floor(fy);
	const tx = fx - x0;
	const ty = fy - y0;
	const channels = data.length / (w * h);
	const wrapCol = (x: number) => (((x % w) + w) % w) * channels;
	const clampRow = (y: number) => (y < 0 ? 0 : y > h - 1 ? h - 1 : y);
	const c0 = wrapCol(x0);
	const c1 = wrapCol(x0 + 1);
	const r0 = clampRow(y0) * w * channels;
	const r1 = clampRow(y0 + 1) * w * channels;
	const top = data[r0 + c0] * (1 - tx) + data[r0 + c1] * tx;
	const bot = data[r1 + c0] * (1 - tx) + data[r1 + c1] * tx;
	const texel = top * (1 - ty) + bot * ty;
	return data instanceof Float32Array ? texel : texel / 255;
}

/**
 * Release the texture and reset the material's displacement slots to inert
 * defaults (scale 1, bias 0); three.js drops the vertex chunk once the map is null.
 */
export function disposeDisplacementFromMaterial(material: MeshStandardMaterial): void {
	if (!material.displacementMap) return;
	material.displacementMap.dispose();
	material.displacementMap = null;
	material.displacementScale = 1;
	material.displacementBias = 0;
	material.needsUpdate = true;
}
