/**
 * The pictures of a cloud bundle's stacked set, `stack` (docs/export-format/
 * tiles.md, *Clouds*). Each is grey: the opacity on top, a gutter, and the
 * height of the cloud tops below, `km = height_km · value / 255`. A half of a
 * tile is `tile_size` rows. A half of a tier is half the tier's width.
 *
 * A bundle without `stack` has only the older set: square grey tiles, and
 * tiers that are white with the opacity in the alpha (`clouds.ts`).
 *
 * Each half is cut from the decoded picture with a crop: a reader uploads and
 * keeps only the half it reads.
 */

/** Rows between the two halves. */
export const STACK_GUTTER = 32;

/** The rows of each half, and the first file row of the height half. The
 *  opacity half starts at row 0. */
export interface StackHalves {
	rows: number;
	heightRow: number;
}

/** The halves of a stacked picture `width` × `height`. A half is as high as a
 *  tile is wide, or half as high as a tier. Throws on a picture of another shape. */
export function stackHalves(width: number, height: number): StackHalves {
	const rows = (height - STACK_GUTTER) / 2;
	if (rows !== width && rows * 2 !== width) {
		throw new Error(`not a stacked cloud picture: ${width} × ${height}`);
	}
	return { rows, heightRow: rows + STACK_GUTTER };
}

/** Bytes that hold the size of a WebP file. */
const WEBP_HEADER = 30;

/** The size of a WebP file, from its first {@link WEBP_HEADER} bytes. */
export function webpSize(bytes: Uint8Array): { width: number; height: number } {
	const tag = (at: number) => String.fromCharCode(...bytes.subarray(at, at + 4));
	if (bytes.length < WEBP_HEADER || tag(0) !== 'RIFF' || tag(8) !== 'WEBP') {
		throw new Error('not a WebP file');
	}
	const u16 = (at: number) => bytes[at] | (bytes[at + 1] << 8);
	const u24 = (at: number) => u16(at) | (bytes[at + 2] << 16);
	switch (tag(12)) {
		case 'VP8 ':
			return { width: u16(26) & 0x3fff, height: u16(28) & 0x3fff };
		case 'VP8L': {
			const bits = u24(21) | (bytes[24] << 24);
			return { width: (bits & 0x3fff) + 1, height: ((bits >>> 14) & 0x3fff) + 1 };
		}
		case 'VP8X':
			return { width: u24(24) + 1, height: u24(27) + 1 };
		default:
			throw new Error(`unknown WebP chunk ${tag(12)}`);
	}
}

/** How a half is decoded. */
export interface HalfOptions {
	/** South row first. */
	flipY?: boolean;
	/** Shrink it to this width as it is decoded. A browser that refuses the
	 *  resize gives it whole. */
	width?: number | null;
}

/**
 * One half of a stacked picture, with the bytes as they are: the opacity, or
 * the heights with `height`. The crop is in the file's rows, before the flip
 * and the resize.
 */
export async function decodeHalf(
	blob: Blob,
	height: boolean,
	{ flipY = false, width = null }: HalfOptions = {}
): Promise<ImageBitmap> {
	const size = webpSize(new Uint8Array(await blob.slice(0, WEBP_HEADER).arrayBuffer()));
	const { rows, heightRow } = stackHalves(size.width, size.height);
	const kept: ImageBitmapOptions = {
		...(flipY && { imageOrientation: 'flipY' }),
		premultiplyAlpha: 'none',
		colorSpaceConversion: 'none'
	};
	const crop = (options: ImageBitmapOptions) =>
		createImageBitmap(blob, 0, height ? heightRow : 0, size.width, rows, options);
	const w = Math.min(width ?? size.width, size.width);
	if (w === size.width) return crop(kept);
	try {
		return await crop({
			...kept,
			resizeWidth: w,
			resizeHeight: Math.max(1, Math.round((rows * w) / size.width)),
			resizeQuality: 'high'
		});
	} catch {
		return crop(kept);
	}
}

/** The halves of one picture, south row first. */
export interface StackPicture {
	opacity: ImageBitmap;
	/** Only where asked for. */
	height?: ImageBitmap;
}

/** Decode the halves of a stacked picture, one after the other. `heights`:
 *  the height half too. */
export async function decodeStack(blob: Blob, heights: boolean): Promise<StackPicture> {
	const opacity = await decodeHalf(blob, false, { flipY: true });
	if (!heights) return { opacity };
	try {
		return { opacity, height: await decodeHalf(blob, true, { flipY: true }) };
	} catch (err) {
		opacity.close();
		throw err;
	}
}

/** Grey opacity to white with that alpha, in place, RGBA. */
export function coverPixels(data: Uint8ClampedArray): void {
	for (let i = 0; i < data.length; i += 4) {
		data[i + 3] = data[i];
		data[i] = data[i + 1] = data[i + 2] = 255;
	}
}

/**
 * `cloudTier`: a texel of the tier as colour and opacity. A grey tier holds the
 * opacity of a white cloud in red. `uCloudTierGrey` is 1 for such a tier.
 */
export const CLOUD_TIER_GLSL = /* glsl */ `
#ifndef CLOUD_TIER
#define CLOUD_TIER
uniform float uCloudTierGrey;
vec4 cloudTier( vec4 texel ) {
	return uCloudTierGrey > 0.5 ? vec4( vec3( 1.0 ), texel.r ) : texel;
}
#endif
`;
